"""Shared Flask route helpers: service access, JSON payload parsing, and error handling."""

from __future__ import annotations

import functools
import secrets
from typing import Any, Callable, Optional, TypeVar

from flask import current_app, g, jsonify, redirect, render_template, request, session, url_for

from services import (
    ROLE_ADMIN,
    ROLE_STUDENT,
    AnalyticsService,
    AuthService,
    BorrowingLimitError,
    ConflictError,
    DuplicateError,
    EmptyUndoStackError,
    ForbiddenError,
    LearningPathService,
    LibraryError,
    LibraryService,
    NotFoundError,
    PreferenceService,
    RecommendationService,
    ReminderScheduler,
    ReminderService,
    SimulationService,
    UnauthorizedError,
    ValidationError,
)


F = TypeVar("F", bound=Callable[..., Any])


def get_library() -> LibraryService:
    return current_app.extensions["library_service"]


def get_simulation() -> SimulationService:
    return current_app.extensions["simulation_service"]


def get_analytics() -> AnalyticsService:
    return current_app.extensions["analytics_service"]


def get_reminder() -> ReminderService:
    return current_app.extensions["reminder_service"]


def get_auth() -> AuthService:
    return current_app.extensions["auth_service"]


def get_preferences() -> PreferenceService:
    return current_app.extensions["preference_service"]


def get_recommendations() -> RecommendationService:
    return current_app.extensions["recommendation_service"]


def get_learning_paths() -> LearningPathService:
    return current_app.extensions["learning_path_service"]


def get_reminder_scheduler() -> ReminderScheduler | None:
    return current_app.extensions.get("reminder_scheduler")


def get_current_user() -> Optional[dict[str, Any]]:
    return getattr(g, "current_user", None)


def get_or_create_csrf_token() -> str:
    token = session.get("csrf_token")
    if not isinstance(token, str) or not token:
        token = secrets.token_hex(32)
        session["csrf_token"] = token
    return token


def _safe_next_url(raw_next: Optional[str], fallback: str) -> str:
    if (
        raw_next
        and isinstance(raw_next, str)
        and raw_next.startswith("/")
        and not raw_next.startswith("//")
        and not raw_next.startswith("/\\")
        and "\n" not in raw_next
        and "\r" not in raw_next
    ):
        return raw_next
    return fallback


def login_required(view: F) -> F:
    """Require an authenticated ADMIN or STUDENT session."""

    @functools.wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if get_current_user() is None:
            if request.path.startswith("/api/"):
                raise UnauthorizedError("Authentication required.")
            return redirect(url_for("auth.login_page", next=request.path))
        return view(*args, **kwargs)

    return wrapped  # type: ignore[return-value]


def admin_required(view: F) -> F:
    """Require an authenticated ADMIN session."""

    @functools.wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = get_current_user()
        if user is None:
            if request.path.startswith("/api/"):
                raise UnauthorizedError("Authentication required.")
            return redirect(url_for("auth.login_page", next=request.path))
        if user.get("role") != ROLE_ADMIN:
            if request.path.startswith("/api/"):
                raise ForbiddenError("Administrator access required.")
            return render_template(
                "forbidden.html",
                message="Administrator privileges are required to access this page.",
            ), 403
        return view(*args, **kwargs)

    return wrapped  # type: ignore[return-value]


def student_required(view: F) -> F:
    """Require an authenticated STUDENT session linked to a student record."""

    @functools.wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        user = get_current_user()
        if user is None:
            if request.path.startswith("/api/"):
                raise UnauthorizedError("Authentication required.")
            return redirect(url_for("auth.login_page", next=request.path))
        if user.get("role") != ROLE_STUDENT or not user.get("student_id"):
            if request.path.startswith("/api/"):
                raise ForbiddenError("Student account access required.")
            return render_template(
                "forbidden.html",
                message="This view is restricted to student accounts.",
            ), 403
        return view(*args, **kwargs)

    return wrapped  # type: ignore[return-value]


def parse_json_body() -> dict[str, Any]:
    """Parse JSON request body strictly as a dictionary."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a valid JSON object.")
    return data


def parse_int_field(
    data: dict[str, Any],
    field: str,
    default: Any = None,
    required: bool = False,
) -> Any:
    """Validate and convert an integer field cleanly."""
    if field not in data or data[field] is None or data[field] == "":
        if required:
            raise ValidationError(f"Field '{field}' is required.")
        return default
    raw = data[field]
    if isinstance(raw, bool):
        raise ValidationError(f"Field '{field}' must be an integer.")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise ValidationError(f"Field '{field}' must be a valid integer.") from exc
    raise ValidationError(f"Field '{field}' must be an integer.")


def success_response(data: Any, status_code: int = 200, message: str | None = None):
    payload: dict[str, Any] = {"ok": True, "data": data}
    if message:
        payload["message"] = message
    return jsonify(payload), status_code


def error_response(message: str, status_code: int = 400, error_type: str = "Error"):
    return jsonify({"ok": False, "error": message, "error_type": error_type}), status_code


def register_error_handlers(app) -> None:
    """Register uniform JSON error handlers for domain and HTTP errors."""

    @app.errorhandler(ValidationError)
    def handle_validation(err: ValidationError):
        return error_response(str(err), 400, "ValidationError")

    @app.errorhandler(BorrowingLimitError)
    def handle_borrowing_limit(err: BorrowingLimitError):
        return error_response(str(err), 400, "BorrowingLimitError")

    @app.errorhandler(EmptyUndoStackError)
    def handle_empty_undo(err: EmptyUndoStackError):
        return error_response(str(err), 400, "EmptyUndoStackError")

    @app.errorhandler(ForbiddenError)
    def handle_forbidden(err: ForbiddenError):
        return error_response(str(err), 403, "ForbiddenError")

    @app.errorhandler(UnauthorizedError)
    def handle_unauthorized(err: UnauthorizedError):
        return error_response(str(err), 401, "UnauthorizedError")

    @app.errorhandler(NotFoundError)
    def handle_not_found(err: NotFoundError):
        return error_response(str(err), 404, "NotFoundError")

    @app.errorhandler(DuplicateError)
    def handle_duplicate(err: DuplicateError):
        return error_response(str(err), 409, "DuplicateError")

    @app.errorhandler(ConflictError)
    def handle_conflict(err: ConflictError):
        payload: dict[str, Any] = {
            "ok": False,
            "error": str(err),
            "error_type": "ConflictError",
        }
        if getattr(err, "details", None):
            payload["details"] = err.details
        return jsonify(payload), 409

    @app.errorhandler(LibraryError)
    def handle_library_error(err: LibraryError):
        return error_response(str(err), 400, "LibraryError")

    @app.errorhandler(404)
    def handle_http_404(_err):
        if request.path.startswith("/api/"):
            return error_response("API endpoint not found.", 404, "NotFound")
        return error_response("Page not found.", 404, "NotFound")

    @app.errorhandler(405)
    def handle_http_405(_err):
        return error_response("HTTP method not allowed.", 405, "MethodNotAllowed")
