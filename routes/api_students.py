"""REST API routes for Student Management."""

from __future__ import annotations

from flask import Blueprint, request

from routes.helpers import (
    get_library,
    parse_int_field,
    parse_json_body,
    success_response,
)
from services.constants import DEFAULT_BORROWING_LIMIT, DEFAULT_STUDENT_PRIORITY

students_bp = Blueprint("api_students", __name__, url_prefix="/api/students")


def _enrich_students(lib, students: list[dict]) -> list[dict]:
    enriched = []
    for student in students:
        allocs = lib.get_active_allocations(student_id=student["student_id"])
        borrowed_books = []
        for alloc in allocs:
            try:
                book = lib.get_book(alloc["book_id"])
                title = book["title"]
            except Exception:
                title = alloc["book_id"]
            borrowed_books.append(
                {
                    "allocation_id": alloc["allocation_id"],
                    "book_id": alloc["book_id"],
                    "title": title,
                    "allocated_at": alloc["allocated_at"],
                }
            )
        enriched.append(
            {
                **student,
                "borrowed_count": len(borrowed_books),
                "borrowed_books": borrowed_books,
            }
        )
    return enriched


@students_bp.get("")
def list_students():
    lib = get_library()
    with lib.state_lock:
        students = _enrich_students(lib, lib.list_students())
    return success_response({"students": students, "count": len(students)})


@students_bp.post("")
def register_student():
    lib = get_library()
    body = parse_json_body()
    borrowing_limit = parse_int_field(
        body, "borrowing_limit", default=DEFAULT_BORROWING_LIMIT
    )
    priority = parse_int_field(
        body, "priority", default=DEFAULT_STUDENT_PRIORITY
    )
    with lib.state_lock:
        student = lib.register_student(
            student_id=body.get("student_id", ""),
            name=body.get("name", ""),
            department=body.get("department", ""),
            borrowing_limit=borrowing_limit,
            priority=priority,
        )
        enriched_student = _enrich_students(lib, [student])[0]
    return success_response(
        {"student": enriched_student},
        status_code=201,
        message="Student registered successfully.",
    )


@students_bp.get("/search")
def search_students():
    lib = get_library()
    query = request.args.get("q", "")
    department = request.args.get("department") or None
    with lib.state_lock:
        matches = lib.search_students(query=query, department=department)
        enriched = _enrich_students(lib, matches)
    return success_response(
        {"students": enriched, "count": len(enriched), "search_algorithm": "linear_search"}
    )
