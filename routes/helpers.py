"""Shared Flask route helpers: service access, JSON payload parsing, and error handling."""

from __future__ import annotations

from typing import Any

from flask import current_app, jsonify, request

from services import (
    AnalyticsService,
    BorrowingLimitError,
    ConflictError,
    DuplicateError,
    EmptyUndoStackError,
    LibraryError,
    LibraryService,
    NotFoundError,
    SimulationService,
    ValidationError,
)


def get_library() -> LibraryService:
    return current_app.extensions["library_service"]


def get_simulation() -> SimulationService:
    return current_app.extensions["simulation_service"]


def get_analytics() -> AnalyticsService:
    return current_app.extensions["analytics_service"]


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

    @app.errorhandler(NotFoundError)
    def handle_not_found(err: NotFoundError):
        return error_response(str(err), 404, "NotFoundError")

    @app.errorhandler(DuplicateError)
    def handle_duplicate(err: DuplicateError):
        return error_response(str(err), 409, "DuplicateError")

    @app.errorhandler(ConflictError)
    def handle_conflict(err: ConflictError):
        return error_response(str(err), 409, "ConflictError")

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
