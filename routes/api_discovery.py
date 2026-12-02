"""
Student Preferences, Favorites, Ratings & Bounded Search History API Routes (Phase 2).

All student-specific endpoints derive identity strictly from the authenticated
session (`get_current_user()["student_id"]`) and enforce `@student_required` + CSRF.
"""

from __future__ import annotations

from typing import Any, Optional

from flask import Blueprint, render_template, request

from routes.helpers import (
    get_current_user,
    get_learning_paths,
    get_preferences,
    get_recommendations,
    login_required,
    parse_json_body,
    student_required,
    success_response,
)
from services.book_service import _UNSET
from services.constants import ROLE_STUDENT, ForbiddenError, ValidationError

discovery_bp = Blueprint("api_discovery", __name__)


def _enforce_no_foreign_student_id(
    session_student_id: str,
    body: Optional[dict[str, Any]] = None,
) -> None:
    """Reject any explicit attempt to supply another student's ID in query or body."""
    query_sid = request.args.get("student_id")
    if query_sid is not None and str(query_sid).strip() and str(query_sid).strip() != session_student_id:
        raise ForbiddenError("Students can only access or modify their own data.")
    if isinstance(body, dict) and body.get("student_id") is not None:
        supplied = str(body.get("student_id", "")).strip()
        if supplied and supplied != session_student_id:
            raise ForbiddenError("Students can only access or modify their own data.")


# ------------------------------------------------------------------
# Student Preferences (STUDENT Role Only)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/preferences")
@student_required
def get_student_preferences():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    prefs = get_preferences().get_preferences(user["student_id"])
    return success_response({"preferences": prefs})


@discovery_bp.put("/api/student/preferences")
@student_required
def update_student_preferences():
    user = get_current_user()
    body = parse_json_body()
    _enforce_no_foreign_student_id(user["student_id"], body)

    updated = get_preferences().update_preferences(
        user["student_id"],
        preferred_categories=(
            body["preferred_categories"] if "preferred_categories" in body else _UNSET
        ),
        interest_keywords=(
            body["interest_keywords"] if "interest_keywords" in body else _UNSET
        ),
        preferred_difficulty=(
            body["preferred_difficulty"] if "preferred_difficulty" in body else _UNSET
        ),
        favorite_book_ids=(
            body["favorite_book_ids"] if "favorite_book_ids" in body else _UNSET
        ),
    )
    return success_response(
        {"preferences": updated},
        message="Preferences updated successfully.",
    )


# ------------------------------------------------------------------
# Personal Favorites (STUDENT Role Only)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/favorites")
@student_required
def get_student_favorites():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    data = get_preferences().get_favorites(user["student_id"])
    return success_response(data)


@discovery_bp.post("/api/student/favorites")
@student_required
def add_student_favorite():
    user = get_current_user()
    body = parse_json_body()
    _enforce_no_foreign_student_id(user["student_id"], body)
    data = get_preferences().add_favorite(user["student_id"], body.get("book_id", ""))
    return success_response(
        data,
        status_code=201,
        message="Book added to favorites.",
    )


@discovery_bp.delete("/api/student/favorites/<book_id>")
@student_required
def remove_student_favorite(book_id: str):
    user = get_current_user()
    body = request.get_json(silent=True)
    _enforce_no_foreign_student_id(user["student_id"], body if isinstance(body, dict) else None)
    data = get_preferences().remove_favorite(user["student_id"], book_id)
    return success_response(data, message="Book removed from favorites.")


# ------------------------------------------------------------------
# Book Ratings (Student CRUD + Anonymized Aggregates)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/ratings")
@student_required
def list_own_ratings():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    data = get_preferences().get_student_ratings(user["student_id"])
    return success_response(data)


@discovery_bp.post("/api/student/ratings")
@student_required
def upsert_student_rating():
    user = get_current_user()
    body = parse_json_body()
    _enforce_no_foreign_student_id(user["student_id"], body)
    result = get_preferences().rate_book(
        user["student_id"],
        body.get("book_id", ""),
        body.get("rating"),
    )
    status_code = 201 if result.get("created") else 200
    return success_response(
        result,
        status_code=status_code,
        message="Book rating saved successfully.",
    )


@discovery_bp.put("/api/student/ratings/<book_id>")
@student_required
def update_student_book_rating(book_id: str):
    user = get_current_user()
    body = parse_json_body()
    _enforce_no_foreign_student_id(user["student_id"], body)
    result = get_preferences().rate_book(
        user["student_id"],
        book_id,
        body.get("rating"),
    )
    return success_response(result, message="Book rating updated successfully.")


@discovery_bp.delete("/api/student/ratings/<book_id>")
@student_required
def delete_student_book_rating(book_id: str):
    user = get_current_user()
    body = request.get_json(silent=True)
    _enforce_no_foreign_student_id(user["student_id"], body if isinstance(body, dict) else None)
    result = get_preferences().delete_rating(user["student_id"], book_id)
    return success_response(result, message="Book rating removed.")


@discovery_bp.get("/api/books/ratings")
@login_required
def get_all_anonymized_book_ratings():
    data = get_preferences().get_all_book_rating_summaries()
    return success_response(data)


@discovery_bp.get("/api/books/<book_id>/rating")
@login_required
def get_anonymized_book_rating(book_id: str):
    user = get_current_user()
    viewer_sid = user["student_id"] if user.get("role") == ROLE_STUDENT else None
    summary = get_preferences().get_book_rating_summary(
        book_id,
        viewer_student_id=viewer_sid,
    )
    return success_response({"rating": summary})


# ------------------------------------------------------------------
# Bounded Privacy-Conscious Recent Search History (STUDENT Role Only)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/search-history")
@student_required
def get_student_search_history():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    data = get_preferences().get_search_history(user["student_id"])
    return success_response(data)


@discovery_bp.post("/api/student/search-history")
@student_required
def record_student_search():
    user = get_current_user()
    body = parse_json_body()
    _enforce_no_foreign_student_id(user["student_id"], body)
    data = get_preferences().record_search(user["student_id"], body.get("query", ""))
    return success_response(data, status_code=201, message="Search term saved.")


@discovery_bp.delete("/api/student/search-history")
@student_required
def clear_student_search_history():
    user = get_current_user()
    body = request.get_json(silent=True)
    _enforce_no_foreign_student_id(user["student_id"], body if isinstance(body, dict) else None)
    data = get_preferences().clear_search_history(user["student_id"])
    return success_response(data, message="Search history cleared.")


def _parse_int_query_param(name: str, default: int) -> int:
    raw = request.args.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError as exc:
        raise ValidationError(f"Query parameter '{name}' must be an integer.") from exc


def _parse_bool_query_param(name: str, default: bool = False) -> bool:
    raw = request.args.get(name)
    if raw is None or not str(raw).strip():
        return default
    cleaned = str(raw).strip().lower()
    if cleaned in ("true", "1", "yes"):
        return True
    if cleaned in ("false", "0", "no"):
        return False
    raise ValidationError(f"Query parameter '{name}' must be a boolean ('true' or 'false').")


# ------------------------------------------------------------------
# Personalized Recommendations & Discovery Sections (Phase 3)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/recommendations")
@student_required
def get_student_recommendations():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    limit = _parse_int_query_param("limit", 10)
    include_unavailable = _parse_bool_query_param("include_unavailable", False)
    include_already_read = _parse_bool_query_param("include_already_read", False)
    category = request.args.get("category") or None
    data = get_recommendations().get_personalized_recommendations(
        user["student_id"],
        limit=limit,
        include_unavailable=include_unavailable,
        include_already_read=include_already_read,
        category=category,
    )
    return success_response(data)


@discovery_bp.get("/api/student/discovery")
@student_required
def get_student_discovery_feed():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    limit = _parse_int_query_param("limit", 8)
    data = get_recommendations().get_discovery_feed(user["student_id"], limit=limit)
    return success_response(data)


@discovery_bp.get("/api/books/<book_id>/similar")
@login_required
def get_book_similar_items(book_id: str):
    user = get_current_user()
    limit = _parse_int_query_param("limit", 6)
    include_unavailable = _parse_bool_query_param("include_unavailable", True)
    viewer_sid = user["student_id"] if user.get("role") == ROLE_STUDENT else None
    data = get_recommendations().get_similar_books(
        book_id,
        limit=limit,
        viewer_student_id=viewer_sid,
        include_unavailable=include_unavailable,
    )
    return success_response(data)


# ------------------------------------------------------------------
# Structured Subject Learning Paths & Student Progress (Phase 4)
# ------------------------------------------------------------------
@discovery_bp.get("/api/student/learning-paths")
@student_required
def get_student_learning_path_query():
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    topic = request.args.get("topic", "")
    data = get_learning_paths().generate_learning_path(user["student_id"], topic)
    return success_response(data)


@discovery_bp.get("/api/student/learning-paths/<path:topic>/progress")
@student_required
def get_student_learning_path_progress(topic: str):
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    data = get_learning_paths().get_learning_path_progress(user["student_id"], topic)
    return success_response(data)


@discovery_bp.get("/api/student/learning-paths/<path:topic>")
@student_required
def get_student_learning_path_by_topic(topic: str):
    user = get_current_user()
    _enforce_no_foreign_student_id(user["student_id"])
    data = get_learning_paths().generate_learning_path(user["student_id"], topic)
    return success_response(data)


# ------------------------------------------------------------------
# Student Smart Discovery Frontend Pages (Phase 5 - STUDENT Role Only)
# ------------------------------------------------------------------
@discovery_bp.get("/student/discover")
@student_required
def student_discover_page():
    return render_template("student_discover.html", active_page="student_discover")


@discovery_bp.get("/student/recommended")
@student_required
def student_recommended_page():
    return render_template("student_recommended.html", active_page="student_recommended")


@discovery_bp.get("/student/categories")
@student_required
def student_categories_page():
    return render_template("student_categories.html", active_page="student_categories")


@discovery_bp.get("/student/learning-paths")
@student_required
def student_learning_paths_page():
    return render_template("student_learning_paths.html", active_page="student_learning_paths")


@discovery_bp.get("/student/favorites")
@student_required
def student_favorites_page():
    return render_template("student_favorites.html", active_page="student_favorites")


@discovery_bp.get("/student/progress")
@student_required
def student_progress_page():
    return render_template("student_progress.html", active_page="student_progress")
