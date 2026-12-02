"""Authentication, Session Management, Student Portal & Admin Account Routes."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from routes.helpers import (
    _safe_next_url,
    admin_required,
    error_response,
    get_auth,
    get_current_user,
    get_or_create_csrf_token,
    get_reminder,
    login_required,
    parse_json_body,
    student_required,
    success_response,
)
from services.constants import ROLE_ADMIN, ROLE_STUDENT, ForbiddenError, LibraryError

auth_bp = Blueprint("auth", __name__)


def _establish_authenticated_session(user: dict) -> str:
    """
    Rotate session state on login to prevent session fixation and issue a fresh CSRF token.
    """
    session.clear()
    csrf_token = secrets.token_hex(32)
    lifetime = current_app.config["PERMANENT_SESSION_LIFETIME"]
    expires_at = (datetime.now(timezone.utc) + lifetime).isoformat()

    session["user_id"] = user["user_id"]
    session["role"] = user["role"]
    session["student_id"] = user.get("student_id")
    session["session_nonce"] = secrets.token_hex(16)
    session["csrf_token"] = csrf_token
    session["expires_at"] = expires_at
    session.permanent = True
    return csrf_token


def _default_home_for_user(user: dict) -> str:
    if user.get("role") == ROLE_STUDENT:
        return url_for("auth.student_dashboard_page")
    return url_for("pages.dashboard_page")


def _auth_rate_key(action: str, identifier: Any) -> str:
    ip = (request.remote_addr or "unknown").strip()
    clean_id = str(identifier or "").strip().lower()[:64]
    return f"{action}:{ip}:{clean_id}"


# ------------------------------------------------------------------
# Login, Logout & Student Self-Activation Pages
# ------------------------------------------------------------------
@auth_bp.get("/login")
def login_page():
    user = get_current_user()
    if user is not None:
        return redirect(_default_home_for_user(user))
    get_or_create_csrf_token()
    return render_template("login.html", error=None, next_url=request.args.get("next", ""))


@auth_bp.post("/login")
def login_form_submit():
    auth = get_auth()
    limiter = current_app.extensions.get("auth_rate_limiter")
    identifier = request.form.get("username", "")
    password = request.form.get("password", "")
    next_url = request.form.get("next", "")
    rate_key = _auth_rate_key("login", identifier)

    if limiter and limiter.is_limited(rate_key):
        get_or_create_csrf_token()
        return (
            render_template(
                "login.html",
                error="Too many failed sign-in attempts. Please wait a few minutes and try again.",
                next_url=next_url,
            ),
            429,
        )

    try:
        user = auth.authenticate(identifier, password)
    except LibraryError as exc:
        if limiter:
            limiter.record_failure(rate_key)
        get_or_create_csrf_token()
        return render_template("login.html", error=str(exc), next_url=next_url), 401

    if limiter:
        limiter.reset(rate_key)
    _establish_authenticated_session(user)
    fallback = _default_home_for_user(user)
    target = _safe_next_url(next_url, fallback)
    if user["role"] == ROLE_STUDENT and not target.startswith("/student"):
        target = fallback
    elif user["role"] == ROLE_ADMIN and target.startswith("/student"):
        target = fallback
    return redirect(target)


@auth_bp.get("/activate")
def activate_student_page():
    user = get_current_user()
    if user is not None:
        return redirect(_default_home_for_user(user))
    get_or_create_csrf_token()
    return render_template("activate_student.html", error=None, form_data={})


@auth_bp.post("/activate")
def activate_student_form_submit():
    auth = get_auth()
    limiter = current_app.extensions.get("auth_rate_limiter")
    student_id = request.form.get("student_id", "")
    name = request.form.get("name", "")
    department = request.form.get("department", "")
    email = request.form.get("email", "")
    password = request.form.get("password", "")
    rate_key = _auth_rate_key("activate", student_id)

    if limiter and limiter.is_limited(rate_key):
        get_or_create_csrf_token()
        return (
            render_template(
                "activate_student.html",
                error="Too many activation attempts. Please wait a few minutes and try again.",
                form_data={
                    "student_id": student_id,
                    "name": name,
                    "department": department,
                    "email": email,
                },
            ),
            429,
        )

    try:
        user = auth.activate_student_account(
            student_id=student_id,
            name=name,
            department=department,
            password=password,
            email=email,
        )
    except LibraryError as exc:
        if limiter:
            limiter.record_failure(rate_key)
        get_or_create_csrf_token()
        return (
            render_template(
                "activate_student.html",
                error=str(exc),
                form_data={
                    "student_id": student_id,
                    "name": name,
                    "department": department,
                    "email": email,
                },
            ),
            400,
        )

    if limiter:
        limiter.reset(rate_key)
    _establish_authenticated_session(user)
    return redirect(url_for("auth.student_dashboard_page"))


@auth_bp.post("/logout")
@login_required
def logout_form_submit():
    session.clear()
    return redirect(url_for("auth.login_page"))


# ------------------------------------------------------------------
# Authentication REST APIs
# ------------------------------------------------------------------
@auth_bp.post("/api/auth/login")
def api_login():
    auth = get_auth()
    limiter = current_app.extensions.get("auth_rate_limiter")
    body = parse_json_body()
    identifier = body.get("username") if body.get("username") is not None else body.get("student_id", "")
    password = body.get("password", "")
    rate_key = _auth_rate_key("login", identifier)
    if limiter and limiter.is_limited(rate_key):
        return error_response(
            "Too many failed sign-in attempts. Please wait before trying again.",
            429,
            "RateLimitError",
        )
    try:
        user = auth.authenticate(identifier, password)
    except LibraryError:
        if limiter:
            limiter.record_failure(rate_key)
        raise
    if limiter:
        limiter.reset(rate_key)
    csrf_token = _establish_authenticated_session(user)
    return success_response(
        {
            "user": user,
            "csrf_token": csrf_token,
            "redirect_to": _default_home_for_user(user),
        },
        message="Signed in successfully.",
    )


@auth_bp.post("/api/auth/logout")
@login_required
def api_logout():
    session.clear()
    return success_response({"logged_out": True}, message="Signed out successfully.")


@auth_bp.get("/api/auth/me")
@login_required
def api_current_user():
    user = get_current_user()
    return success_response(
        {
            "user": user,
            "csrf_token": get_or_create_csrf_token(),
        }
    )


@auth_bp.post("/api/auth/activate-student")
def api_activate_student():
    auth = get_auth()
    limiter = current_app.extensions.get("auth_rate_limiter")
    body = parse_json_body()
    student_id = body.get("student_id", "")
    rate_key = _auth_rate_key("activate", student_id)
    if limiter and limiter.is_limited(rate_key):
        return error_response(
            "Too many activation attempts. Please wait before trying again.",
            429,
            "RateLimitError",
        )
    try:
        user = auth.activate_student_account(
            student_id=student_id,
            name=body.get("name", ""),
            department=body.get("department", ""),
            password=body.get("password", ""),
            email=body.get("email"),
        )
    except LibraryError:
        if limiter:
            limiter.record_failure(rate_key)
        raise
    if limiter:
        limiter.reset(rate_key)
    csrf_token = _establish_authenticated_session(user)
    return success_response(
        {
            "user": user,
            "csrf_token": csrf_token,
            "redirect_to": _default_home_for_user(user),
        },
        status_code=201,
        message="Student account activated successfully.",
    )


@auth_bp.post("/api/auth/admin/student-accounts")
@admin_required
def api_admin_provision_student_account():
    auth = get_auth()
    body = parse_json_body()
    student_id = body.get("student_id", "")
    password = body.get("password", "")
    user = auth.create_or_update_student_account(
        student_id=student_id,
        password=password,
        allow_reset=True,
    )
    return success_response(
        {"user": user},
        status_code=201,
        message=f"Student login credentials saved for '{user['student_id']}'.",
    )


# ------------------------------------------------------------------
# Student Portal Pages & Isolated APIs (STUDENT Role Only)
# ------------------------------------------------------------------
@auth_bp.get("/student")
@student_required
def student_dashboard_page():
    return render_template("student_dashboard.html", active_page="student_dashboard")


@auth_bp.get("/student/catalog")
@student_required
def student_catalog_page():
    return render_template("student_catalog.html", active_page="student_catalog")


@auth_bp.get("/student/notifications")
@student_required
def student_notifications_page():
    return render_template("student_notifications.html", active_page="student_notifications")


@auth_bp.get("/api/student/dashboard")
@student_required
def api_student_dashboard():
    user = get_current_user()
    auth = get_auth()
    data = auth.get_student_dashboard_data(user["student_id"])
    return success_response(data)


@auth_bp.get("/api/student/notifications")
@student_required
def api_student_own_notifications():
    user = get_current_user()
    reminder = get_reminder()
    unread_only = request.args.get("unread_only", "false").lower() == "true"
    data = reminder.get_student_notifications(
        student_id=user["student_id"],
        unread_only=unread_only,
    )
    return success_response(data)


@auth_bp.post("/api/student/notifications/<notification_id>/read")
@student_required
def api_student_mark_notification_read(notification_id: str):
    user = get_current_user()
    reminder = get_reminder()
    body = request.get_json(silent=True)
    if isinstance(body, dict) and body.get("student_id") is not None:
        supplied = str(body.get("student_id", "")).strip()
        if supplied and supplied != user["student_id"]:
            raise ForbiddenError("Cannot impersonate another student.")
    updated = reminder.mark_notification_read(
        notification_id=notification_id,
        student_id=user["student_id"],
    )
    return success_response(
        {"notification": updated},
        message="Notification marked as read.",
    )


@auth_bp.post("/api/student/notifications/read-all")
@student_required
def api_student_mark_all_notifications_read():
    user = get_current_user()
    reminder = get_reminder()
    result = reminder.mark_all_student_notifications_read(student_id=user["student_id"])
    return success_response(
        result,
        message=f"Marked {result['marked_read']} notification(s) as read.",
    )
