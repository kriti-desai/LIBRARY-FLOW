"""
Flask Application Entry Point for LIBRARY FLOW – Smart Library Resource Allocation & Simulation System.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from flask import Flask, g, render_template, request, session

from persistence import DEFAULT_DATA_FILE
from routes import (
    auth_bp,
    books_bp,
    discovery_bp,
    operations_bp,
    pages_bp,
    register_error_handlers,
    simulation_bp,
    students_bp,
)
from routes.helpers import get_or_create_csrf_token
from services import (
    DEFAULT_BORROW_DURATION_DAYS,
    DEFAULT_OVERDUE_REMINDER_INTERVAL_DAYS,
    DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS,
    DEFAULT_SESSION_LIFETIME_MINUTES,
    AnalyticsService,
    AuthService,
    EmailSettings,
    ForbiddenError,
    LearningPathService,
    LibraryService,
    PreferenceService,
    RecommendationService,
    ReminderService,
    SimulationService,
    get_or_start_scheduler,
    parse_iso_datetime,
)

logger = logging.getLogger(__name__)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


class AuthRateLimiter:
    """Thread-safe sliding-window rate limiter for authentication & activation failures."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        max_attempts: int = 10,
        window_seconds: int = 300,
    ) -> None:
        self.enabled = enabled
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = max(1, int(window_seconds))
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _prune_locked(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        recent = [ts for ts in self._failures.get(key, ()) if ts > cutoff]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def is_limited(self, key: str) -> bool:
        if not self.enabled:
            return False
        now = time.monotonic()
        with self._lock:
            return len(self._prune_locked(key, now)) >= self.max_attempts

    def record_failure(self, key: str) -> int:
        if not self.enabled:
            return 0
        now = time.monotonic()
        with self._lock:
            # Cap distinct bucket keys to protect memory against high-cardinality floods
            if key not in self._failures and len(self._failures) >= 5000:
                self._failures.clear()
            recent = self._prune_locked(key, now)
            recent.append(now)
            self._failures[key] = recent
            return len(recent)

    def reset(self, key: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._failures.pop(key, None)


def create_app(test_config: Optional[dict[str, Any]] = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )

    cfg_overrides = dict(test_config or {})
    is_testing = bool(cfg_overrides.get("TESTING", False))
    is_production = bool(os.environ.get("RENDER")) or (
        os.environ.get("LIBRARY_FLOW_ENV", "").strip().lower() == "production"
    )

    configured_secret = cfg_overrides.get("SECRET_KEY") or os.environ.get("SECRET_KEY")
    if not configured_secret:
        if is_production and not is_testing:
            raise RuntimeError(
                "SECRET_KEY environment variable is required in production."
            )
        configured_secret = secrets.token_hex(32)

    lifetime_minutes = int(
        cfg_overrides.get(
            "SESSION_LIFETIME_MINUTES",
            os.environ.get("SESSION_LIFETIME_MINUTES", str(DEFAULT_SESSION_LIFETIME_MINUTES)),
        )
    )

    app.config.from_mapping(
        SECRET_KEY=configured_secret,
        JSON_SORT_KEYS=False,
        STORE_PATH=str(DEFAULT_DATA_FILE),
        BORROW_DURATION_DAYS=DEFAULT_BORROW_DURATION_DAYS,
        OVERDUE_REMINDER_INTERVAL_DAYS=DEFAULT_OVERDUE_REMINDER_INTERVAL_DAYS,
        REMINDER_SCHEDULER_ENABLED=_env_bool("REMINDER_SCHEDULER_ENABLED", True),
        REMINDER_CHECK_INTERVAL_SECONDS=int(
            os.environ.get(
                "REMINDER_CHECK_INTERVAL_SECONDS",
                str(DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS),
            )
        ),
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=lifetime_minutes),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=_env_bool("SESSION_COOKIE_SECURE", is_production),
        CSRF_ENABLED=True,
        AUTH_RATE_LIMIT_ENABLED=_env_bool("AUTH_RATE_LIMIT_ENABLED", True),
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=int(os.environ.get("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "10")),
        AUTH_RATE_LIMIT_WINDOW_SECONDS=int(os.environ.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", "300")),
        ADMIN_USERNAME=os.environ.get("ADMIN_USERNAME"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD"),
        TESTING=False,
    )
    if test_config:
        app.config.update(test_config)
        app.config["SECRET_KEY"] = configured_secret

    store_path = Path(app.config["STORE_PATH"])
    library_service = LibraryService(
        store_path=store_path,
        borrow_duration_days=int(app.config["BORROW_DURATION_DAYS"]),
    )
    simulation_service = SimulationService(library_service=library_service)
    analytics_service = AnalyticsService(library_service=library_service)
    email_settings = app.config.get("EMAIL_SETTINGS") or EmailSettings.from_env()
    reminder_service = ReminderService(
        library_service=library_service,
        email_settings=email_settings,
        overdue_interval_days=int(app.config["OVERDUE_REMINDER_INTERVAL_DAYS"]),
    )
    auth_service = AuthService(library_service=library_service)
    preference_service = PreferenceService(library_service=library_service)
    recommendation_service = RecommendationService(
        library_service=library_service,
        preference_service=preference_service,
    )
    learning_path_service = LearningPathService(library_service=library_service)
    auth_service.ensure_admin_from_config(
        app.config.get("ADMIN_USERNAME"),
        app.config.get("ADMIN_PASSWORD"),
    )
    if not auth_service.has_admin_account() and not app.config["TESTING"]:
        logger.warning(
            "No ADMIN account configured. Set ADMIN_USERNAME and ADMIN_PASSWORD or run 'flask --app app create-admin'."
        )

    app.extensions["library_service"] = library_service
    app.extensions["simulation_service"] = simulation_service
    app.extensions["analytics_service"] = analytics_service
    app.extensions["reminder_service"] = reminder_service
    app.extensions["auth_service"] = auth_service
    app.extensions["preference_service"] = preference_service
    app.extensions["recommendation_service"] = recommendation_service
    app.extensions["learning_path_service"] = learning_path_service
    app.extensions["auth_rate_limiter"] = AuthRateLimiter(
        enabled=bool(app.config.get("AUTH_RATE_LIMIT_ENABLED", True)),
        max_attempts=int(app.config.get("AUTH_RATE_LIMIT_MAX_ATTEMPTS", 10)),
        window_seconds=int(app.config.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", 300)),
    )

    # Do not auto-start background threads during unit tests unless explicitly enabled
    explicit_scheduler_override = bool(
        test_config and "REMINDER_SCHEDULER_ENABLED" in test_config
    )
    should_start_scheduler = bool(app.config["REMINDER_SCHEDULER_ENABLED"]) and (
        not app.config["TESTING"] or explicit_scheduler_override
    )
    is_werkzeug_parent = bool(
        app.config.get("DEBUG")
        and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    )
    scheduler = None
    if should_start_scheduler and not is_werkzeug_parent:
        scheduler = get_or_start_scheduler(
            store_path=store_path,
            reminder_service=reminder_service,
            enabled=True,
            interval_seconds=int(app.config["REMINDER_CHECK_INTERVAL_SECONDS"]),
            run_on_start=True,
        )
    app.extensions["reminder_scheduler"] = scheduler

    @app.before_request
    def _authenticate_and_protect_csrf():
        g.current_user = None
        user_id = session.get("user_id")
        if user_id:
            expires_at = session.get("expires_at")
            expired = False
            if not isinstance(expires_at, str) or not expires_at:
                expired = True
            else:
                try:
                    expired = datetime.now(timezone.utc) >= parse_iso_datetime(expires_at)
                except ValueError:
                    expired = True
            if expired:
                session.clear()
            else:
                user = auth_service.get_user_by_id(user_id)
                if user is None or user.get("role") != session.get("role"):
                    session.clear()
                else:
                    g.current_user = user

        # Enforce CSRF protection on state-changing requests
        if app.config.get("CSRF_ENABLED", True) and request.method in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ):
            pre_session_api = (
                request.path in ("/api/auth/login", "/api/auth/activate-student")
                and g.current_user is None
                and not session.get("csrf_token")
            )
            if not pre_session_api:
                expected_csrf = session.get("csrf_token")
                provided_csrf = (
                    request.headers.get("X-CSRF-Token")
                    or request.form.get("csrf_token")
                    or ""
                )
                if (
                    not isinstance(expected_csrf, str)
                    or not expected_csrf
                    or not hmac.compare_digest(expected_csrf, str(provided_csrf))
                ):
                    if request.path.startswith("/api/"):
                        raise ForbiddenError("Invalid or missing CSRF token.")
                    return (
                        render_template(
                            "forbidden.html",
                            message="Invalid or expired security token (CSRF). Please refresh and try again.",
                        ),
                        403,
                    )

    @app.after_request
    def _apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path.startswith("/api/") or getattr(g, "current_user", None) is not None:
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_template_global(get_or_create_csrf_token, name="csrf_token")

    @app.context_processor
    def _inject_auth_context():
        return {
            "current_user": getattr(g, "current_user", None),
            "csrf_token": get_or_create_csrf_token,
        }

    @app.cli.command("run-reminders")
    def run_reminders_cli() -> None:
        """Execute one idempotent due-date reminder check (for Render Cron Jobs)."""
        summary = reminder_service.process_due_reminders()
        print(
            f"Checked {summary['checked_allocations']} allocation(s); "
            f"created {summary['created_notifications']} notification(s); "
            f"sent {summary['emails_sent']} email(s)."
        )

    @app.cli.command("create-admin")
    def create_admin_cli() -> None:
        """Create or update the initial ADMIN account interactively or via env vars."""
        import getpass

        username = os.environ.get("ADMIN_USERNAME") or input("Admin username: ").strip()
        password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass(
            "Admin password (min 8 chars): "
        )
        admin = auth_service.ensure_admin_from_config(
            username, password, sync_password_if_exists=True
        )
        if admin is None:
            print("Admin username and password are required.")
            return
        print(f"Administrator account ready: {admin['username']} ({admin['user_id']})")

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(books_bp)
    app.register_blueprint(discovery_bp)
    app.register_blueprint(students_bp)
    app.register_blueprint(operations_bp)
    app.register_blueprint(simulation_bp)
    register_error_handlers(app)

    return app


_is_test_runner = ("unittest" in sys.modules) or ("pytest" in sys.modules)
_is_main_reloader_parent = (__name__ == "__main__") and (
    os.environ.get("WERKZEUG_RUN_MAIN") != "true"
)
app = create_app(
    {"REMINDER_SCHEDULER_ENABLED": False, "TESTING": _is_test_runner}
    if (_is_main_reloader_parent or _is_test_runner)
    else None
)


if __name__ == "__main__":
    _is_prod = bool(os.environ.get("RENDER")) or (
        os.environ.get("LIBRARY_FLOW_ENV", "").strip().lower() == "production"
    )
    _debug_mode = _env_bool("FLASK_DEBUG", not _is_prod)
    _port = int(os.environ.get("PORT", "5000"))
    _host = os.environ.get("HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    app.run(host=_host, port=_port, debug=_debug_mode)
