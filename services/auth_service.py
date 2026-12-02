"""
Authentication & Role-Based Access Control Service for LIBRARY FLOW.

Handles:
- Secure password hashing & verification via Werkzeug (`generate_password_hash` / `check_password_hash`)
- Environment-driven / CLI administrator setup (no hardcoded default admin credentials)
- Student account activation linked to existing `StudentService` records (no duplicate or fabricated students)
- Admin-provisioned student credentials
- Safe credential lookup & session user validation (never exposing password hashes)
"""

from __future__ import annotations

import getpass
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from services.constants import (
    MIN_PASSWORD_LENGTH,
    ROLE_ADMIN,
    ROLE_STUDENT,
    ConflictError,
    DuplicateError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from services.library_service import LibraryService


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_username(username: Any) -> str:
    if not isinstance(username, str):
        raise ValidationError("Username must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in username):
        raise ValidationError("Username contains invalid control characters.")
    clean = username.strip()
    if not clean or len(clean) > 128:
        raise ValidationError("Username must be between 1 and 128 characters.")
    if any(ch.isspace() for ch in clean):
        raise ValidationError("Username cannot contain whitespace.")
    return clean.lower()


def validate_password(password: Any) -> str:
    if not isinstance(password, str):
        raise ValidationError("Password must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in password):
        raise ValidationError("Password contains invalid control characters.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(password) > 256:
        raise ValidationError("Password exceeds maximum allowed length (256 characters).")
    return password


def sanitize_user(user: dict[str, Any]) -> dict[str, Any]:
    """Return a public-safe user dictionary without password_hash."""
    return {
        "user_id": user["user_id"],
        "username": user["username"],
        "role": user["role"],
        "student_id": user.get("student_id"),
        "is_active": bool(user.get("is_active", True)),
        "created_at": user.get("created_at"),
    }


class AuthService:
    """Manages ADMIN and STUDENT user accounts and credential verification."""

    def __init__(self, library_service: LibraryService) -> None:
        self.library = library_service

    def has_admin_account(self) -> bool:
        with self.library.state_lock:
            return any(
                u.get("role") == ROLE_ADMIN and u.get("is_active", True)
                for u in self.library.users
            )

    def ensure_admin_from_config(
        self,
        username: Optional[str],
        password: Optional[str],
        *,
        sync_password_if_exists: bool = False,
    ) -> Optional[dict[str, Any]]:
        """
        Idempotently ensure an initial ADMIN account exists when configured via
        environment variables or explicit setup. Never creates duplicate admin accounts.
        """
        if not username or not password:
            return None

        clean_username = validate_username(username)
        clean_password = validate_password(password)

        with self.library.state_lock:
            existing = next(
                (u for u in self.library.users if u.get("username") == clean_username),
                None,
            )
            if existing is not None:
                if existing.get("role") != ROLE_ADMIN:
                    raise ConflictError(
                        f"Username '{clean_username}' is already assigned to a non-admin account."
                    )
                if sync_password_if_exists and not check_password_hash(
                    existing["password_hash"], clean_password
                ):
                    existing["password_hash"] = generate_password_hash(clean_password)
                    existing["updated_at"] = _utc_now()
                    self.library.save()
                return sanitize_user(existing)

            # Avoid creating a second admin account if one already exists under another name
            existing_admin = next(
                (u for u in self.library.users if u.get("role") == ROLE_ADMIN),
                None,
            )
            if existing_admin is not None:
                return sanitize_user(existing_admin)

            now = _utc_now()
            user_record = {
                "user_id": self.library._next_user_id(),
                "username": clean_username,
                "role": ROLE_ADMIN,
                "student_id": None,
                "password_hash": generate_password_hash(clean_password),
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
            self.library.users.append(user_record)
            self.library.save()
            return sanitize_user(user_record)

    def create_or_update_student_account(
        self,
        student_id: str,
        password: str,
        *,
        allow_reset: bool = True,
    ) -> dict[str, Any]:
        """
        Admin-controlled creation or password reset for a student account linked to
        an existing StudentService record.
        """
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValidationError("Student ID is required.")
        clean_student_id = student_id.strip()
        clean_password = validate_password(password)
        canonical_username = validate_username(clean_student_id)

        with self.library.state_lock:
            student = self.library.students.get_student(clean_student_id)

            # Ensure username doesn't collide with an ADMIN account
            collision = next(
                (
                    u
                    for u in self.library.users
                    if u.get("username") == canonical_username and u.get("role") != ROLE_STUDENT
                ),
                None,
            )
            if collision is not None:
                raise ConflictError(
                    f"Cannot create student login '{canonical_username}'; username belongs to an admin."
                )

            existing = next(
                (
                    u
                    for u in self.library.users
                    if u.get("role") == ROLE_STUDENT and u.get("student_id") == student["student_id"]
                ),
                None,
            )
            now = _utc_now()
            if existing is not None:
                if not allow_reset:
                    raise DuplicateError(
                        f"Student account for '{student['student_id']}' is already activated."
                    )
                existing["password_hash"] = generate_password_hash(clean_password)
                existing["is_active"] = True
                existing["updated_at"] = now
                self.library.save()
                return sanitize_user(existing)

            user_record = {
                "user_id": self.library._next_user_id(),
                "username": canonical_username,
                "role": ROLE_STUDENT,
                "student_id": student["student_id"],
                "password_hash": generate_password_hash(clean_password),
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
            self.library.users.append(user_record)
            self.library.save()
            return sanitize_user(user_record)

    def activate_student_account(
        self,
        student_id: str,
        name: str,
        department: str,
        password: str,
        email: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Safe student self-activation against an existing registered student record.
        Requires matching Student ID, Name, Department (and Email if already configured
        on the student record), and only succeeds if not already activated.
        """
        if not isinstance(student_id, str) or not student_id.strip():
            raise ValidationError("Student ID is required.")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Full name is required for verification.")
        if not isinstance(department, str) or not department.strip():
            raise ValidationError("Department is required for verification.")

        clean_student_id = student_id.strip()
        clean_name = name.strip().lower()
        clean_dept = department.strip().lower()
        clean_password = validate_password(password)

        with self.library.state_lock:
            try:
                student = self.library.students.get_student(clean_student_id)
            except NotFoundError as exc:
                raise ValidationError(
                    "Student verification failed. Confirm your Student ID, name, and department."
                ) from exc

            if (
                student["name"].strip().lower() != clean_name
                or student["department"].strip().lower() != clean_dept
            ):
                raise ValidationError(
                    "Student verification failed. Confirm your Student ID, name, and department."
                )

            existing_email = student.get("email")
            if existing_email:
                provided_email = str(email or "").strip().lower()
                if provided_email != existing_email.strip().lower():
                    raise ValidationError(
                        "Student verification failed. Provide the registered email address for this student."
                    )

            return self.create_or_update_student_account(
                student["student_id"],
                clean_password,
                allow_reset=False,
            )

    def authenticate(self, identifier: Any, password: Any) -> dict[str, Any]:
        """
        Verify username (or student ID / student email for activated student accounts)
        and password against stored Werkzeug hashes.
        """
        if not isinstance(identifier, str) or not identifier.strip():
            raise UnauthorizedError("Invalid username or password.")
        if not isinstance(password, str) or not password:
            raise UnauthorizedError("Invalid username or password.")

        clean_ident = identifier.strip().lower()
        with self.library.state_lock:
            matched_user = next(
                (u for u in self.library.users if u.get("username") == clean_ident),
                None,
            )
            # Also allow activated students to sign in using their configured email if unique
            if matched_user is None and "@" in clean_ident:
                email_matches = [
                    s["student_id"]
                    for s in self.library.students.list_students()
                    if (s.get("email") or "").strip().lower() == clean_ident
                ]
                if len(email_matches) == 1:
                    target_sid = email_matches[0]
                    matched_user = next(
                        (
                            u
                            for u in self.library.users
                            if u.get("role") == ROLE_STUDENT and u.get("student_id") == target_sid
                        ),
                        None,
                    )

            if matched_user is None or not matched_user.get("is_active", True):
                raise UnauthorizedError("Invalid username or password.")

            if not check_password_hash(matched_user["password_hash"], password):
                raise UnauthorizedError("Invalid username or password.")

            if matched_user["role"] == ROLE_STUDENT:
                try:
                    self.library.students.get_student(matched_user.get("student_id") or "")
                except NotFoundError as exc:
                    raise UnauthorizedError("Associated student record no longer exists.") from exc

            return sanitize_user(matched_user)

    def get_user_by_id(self, user_id: str) -> Optional[dict[str, Any]]:
        if not isinstance(user_id, str) or not user_id.strip():
            return None
        with self.library.state_lock:
            found = next(
                (u for u in self.library.users if u.get("user_id") == user_id),
                None,
            )
            if found is None or not found.get("is_active", True):
                return None
            if found["role"] == ROLE_STUDENT:
                try:
                    self.library.students.get_student(found.get("student_id") or "")
                except NotFoundError:
                    return None
            return sanitize_user(found)

    def list_student_account_statuses(self) -> dict[str, bool]:
        """Return mapping of student_id -> activated boolean (never exposing credentials)."""
        with self.library.state_lock:
            return {
                u["student_id"]: bool(u.get("is_active", True))
                for u in self.library.users
                if u.get("role") == ROLE_STUDENT and u.get("student_id")
            }

    def get_student_dashboard_data(self, student_id: str) -> dict[str, Any]:
        """
        Return strictly the authenticated student's own profile, active loans + due dates,
        overdue summary, requests/waiting status, and borrowing history.
        """
        with self.library.state_lock:
            student = self.library.students.get_student(student_id)
            active_due = self.library.get_due_date_records(student_id=None)["active_borrowings"]
            own_active = [r for r in active_due if r["student_id"] == student["student_id"]]
            own_overdue = [r for r in own_active if r["status"] == "OVERDUE"]

            raw_reqs = self.library.get_requests(student_id=student["student_id"])
            own_requests: list[dict[str, Any]] = []
            for req in reversed(raw_reqs):
                book_rec = self.library.books.book_index.get(req["book_id"])
                book_title = book_rec["title"] if book_rec is not None else req["book_id"]
                wait_pos = (
                    self.library.get_waiting_position(req["book_id"], student["student_id"])
                    if req["status"] == "WAITING"
                    else None
                )
                own_requests.append(
                    {
                        "request_id": req["request_id"],
                        "book_id": req["book_id"],
                        "book_title": book_title,
                        "status": req["status"],
                        "waiting_position": wait_pos if wait_pos != -1 else None,
                        "due_date": req["due_at"][:10] if req.get("due_at") else None,
                        "created_at": req.get("created_at"),
                    }
                )

            all_returned = self.library.get_due_date_records()["returned_transactions"]
            own_history = [r for r in all_returned if r["student_id"] == student["student_id"]]
            unread_count = sum(
                1
                for n in self.library.notifications
                if n.get("student_id") == student["student_id"] and not n.get("is_read")
            )

            return {
                "profile": {
                    "student_id": student["student_id"],
                    "name": student["name"],
                    "department": student["department"],
                    "borrowing_limit": student["borrowing_limit"],
                    "priority": student["priority"],
                    "email": student.get("email"),
                    "borrowed_count": len(own_active),
                },
                "summary": {
                    "active_borrowed": len(own_active),
                    "borrowing_limit": student["borrowing_limit"],
                    "overdue_count": len(own_overdue),
                    "waiting_count": sum(1 for r in own_requests if r["status"] == "WAITING"),
                    "unread_notifications": unread_count,
                },
                "active_borrowings": own_active,
                "overdue_books": own_overdue,
                "requests": own_requests,
                "borrowing_history": own_history,
            }


def main() -> int:
    """Interactive CLI helper to create the initial ADMIN account safely."""
    from persistence import DEFAULT_DATA_FILE

    store_path = Path(os.environ.get("STORE_PATH", str(DEFAULT_DATA_FILE)))
    lib = LibraryService(store_path=store_path)
    auth = AuthService(lib)

    username = os.environ.get("ADMIN_USERNAME") or input("Admin username: ").strip()
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password (min 8 chars): ")
    admin = auth.ensure_admin_from_config(username, password, sync_password_if_exists=True)
    if admin is None:
        print("Admin username and password are required.")
        return 1
    print(f"Administrator account ready: {admin['username']} ({admin['user_id']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
