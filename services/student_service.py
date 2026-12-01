"""
Student Management Service.

Uses manually implemented Linear Search (`linear_search_item`, `linear_search_all`)
for locating registered students by ID, name, or department.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from dsa.searching import linear_search_all, linear_search_item
from services.constants import (
    DEFAULT_BORROWING_LIMIT,
    DEFAULT_STUDENT_PRIORITY,
    MAX_PRIORITY,
    MIN_PRIORITY,
    DuplicateError,
    NotFoundError,
    ValidationError,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StudentService:
    """Manages student registration, borrowing limits, priorities, and search."""

    def __init__(self) -> None:
        self._students: list[dict[str, Any]] = []

    def clear(self) -> None:
        self._students = []

    def load_students(self, students: list[dict[str, Any]]) -> None:
        """Load persisted student records."""
        self._students = [dict(s) for s in students]

    def export_students(self) -> list[dict[str, Any]]:
        """Export student records for JSON persistence."""
        return [dict(s) for s in self._students]

    def register_student(
        self,
        student_id: str,
        name: str,
        department: str,
        borrowing_limit: int = DEFAULT_BORROWING_LIMIT,
        priority: int = DEFAULT_STUDENT_PRIORITY,
    ) -> dict[str, Any]:
        """Register a new student after validating fields and uniqueness via Linear Search."""
        clean_id = str(student_id).strip()
        clean_name = str(name).strip()
        clean_dept = str(department).strip()

        if not clean_id:
            raise ValidationError("Student ID is required.")
        if not clean_name:
            raise ValidationError("Student name is required.")
        if not clean_dept:
            raise ValidationError("Department is required.")
        if not isinstance(borrowing_limit, int) or isinstance(borrowing_limit, bool) or borrowing_limit < 1:
            raise ValidationError("Borrowing limit must be a positive integer (>= 1).")
        if (
            not isinstance(priority, int)
            or isinstance(priority, bool)
            or priority < MIN_PRIORITY
            or priority > MAX_PRIORITY
        ):
            raise ValidationError(f"Priority must be an integer between {MIN_PRIORITY} and {MAX_PRIORITY}.")

        existing = linear_search_item(
            self._students, clean_id, key=lambda s: s["student_id"]
        )
        if existing is not None:
            raise DuplicateError(f"Student ID '{clean_id}' is already registered.")

        student_record: dict[str, Any] = {
            "student_id": clean_id,
            "name": clean_name,
            "department": clean_dept,
            "borrowing_limit": borrowing_limit,
            "priority": priority,
            "created_at": _utc_now(),
        }
        self._students.append(student_record)
        return dict(student_record)

    def get_student(self, student_id: str) -> dict[str, Any]:
        """Locate a student by exact `student_id` using manual Linear Search."""
        clean_id = str(student_id).strip()
        found = linear_search_item(
            self._students, clean_id, key=lambda s: s["student_id"]
        )
        if found is None:
            raise NotFoundError(f"Student '{clean_id}' not found.")
        return dict(found)

    def search_students(
        self,
        query: str = "",
        department: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """
        Search students by ID, name, or department using manual `linear_search_all`.
        """
        q = str(query).strip().lower()
        dept_filter = str(department).strip().lower() if department else None

        def matches(student: dict[str, Any]) -> bool:
            if dept_filter and student["department"].lower() != dept_filter:
                return False
            if not q:
                return True
            return (
                q in student["student_id"].lower()
                or q in student["name"].lower()
                or q in student["department"].lower()
            )

        return [dict(s) for s in linear_search_all(self._students, predicate=matches)]

    def list_students(self) -> list[dict[str, Any]]:
        """Return all registered students."""
        return [dict(s) for s in self._students]
