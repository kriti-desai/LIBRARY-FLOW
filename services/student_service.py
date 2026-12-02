"""
Student Management Service.

Uses manually implemented Linear Search (`linear_search_item`, `linear_search_all`)
for locating registered students by ID, name, or department.
"""

from __future__ import annotations

import re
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


_EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
MAX_EMAIL_LENGTH = 254


def validate_optional_email(email: Any) -> Optional[str]:
    """Validate and normalize an optional email address without fabricating defaults."""
    if email is None:
        return None
    if not isinstance(email, str):
        raise ValidationError("Email address must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in email):
        raise ValidationError("Email address contains invalid control characters.")
    trimmed = email.strip()
    if not trimmed:
        return None
    if len(trimmed) > MAX_EMAIL_LENGTH or not _EMAIL_PATTERN.match(trimmed):
        raise ValidationError("Email address format is invalid.")
    return trimmed.lower()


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
        self._students = []
        for s in students:
            rec = dict(s)
            if "email" not in rec:
                rec["email"] = None
            self._students.append(rec)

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
        email: Optional[str] = None,
    ) -> dict[str, Any]:
        """Register a new student after validating fields and uniqueness via Linear Search."""
        clean_id = str(student_id).strip()
        clean_name = str(name).strip()
        clean_dept = str(department).strip()
        clean_email = validate_optional_email(email)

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
            "email": clean_email,
            "created_at": _utc_now(),
        }
        self._students.append(student_record)
        return dict(student_record)

    def update_student_email(
        self,
        student_id: str,
        email: Optional[str],
    ) -> dict[str, Any]:
        """Configure or clear a student's optional email address safely."""
        clean_id = str(student_id).strip()
        found = linear_search_item(
            self._students, clean_id, key=lambda s: s["student_id"]
        )
        if found is None:
            raise NotFoundError(f"Student '{clean_id}' not found.")
        found["email"] = validate_optional_email(email)
        return dict(found)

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
