"""
Core Library Business Logic Service (`LibraryService`).

Coordinates:
- BookService (SinglyLinkedList + HashTable + Merge/Bubble Sort + Binary Search)
- StudentService (Linear Search + Borrowing limits + Priorities)
- WaitingListService (Queue for FIFO, PriorityQueue for Priority & Fairness-Aware)
- Stack (LIFO Transaction Undo Stack)
- JsonStore (Atomic JSON persistence across restarts)
"""

from __future__ import annotations

import functools
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from dsa import Stack, merge_sort
from dsa.searching import linear_search_all, linear_search_item
from persistence import DEFAULT_DATA_FILE, JsonStore
from services.book_service import _UNSET, BookService, parse_book_scan_payload
from services.constants import (
    DEFAULT_BORROW_DURATION_DAYS,
    DEFAULT_BORROWING_LIMIT,
    DEFAULT_STUDENT_PRIORITY,
    DUE_SOON_THRESHOLD_DAYS,
    DUE_STATUS_DUE_SOON,
    DUE_STATUS_DUE_TODAY,
    DUE_STATUS_ON_TIME,
    DUE_STATUS_OVERDUE,
    POLICY_FIFO,
    STATUS_ALLOCATED,
    STATUS_CANCELLED,
    STATUS_RETURNED,
    STATUS_WAITING,
    TX_ISSUE,
    TX_RETURN,
    TX_UNDO,
    TX_WAITLIST,
    VALID_POLICIES,
    BorrowingLimitError,
    ConflictError,
    DuplicateError,
    EmptyUndoStackError,
    NotFoundError,
    ValidationError,
)
from services.student_service import StudentService
from services.waiting_list_service import WaitingListService


F = TypeVar("F", bound=Callable[..., Any])


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso_datetime(iso_value: str) -> datetime:
    """Parse an ISO-8601 timestamp string and normalize it to UTC."""
    dt = datetime.fromisoformat(str(iso_value).strip())
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_due_date_iso(
    issued_at_iso: str,
    duration_days: int = DEFAULT_BORROW_DURATION_DAYS,
) -> str:
    """Calculate a UTC ISO-8601 due date timestamp from an issue timestamp."""
    if isinstance(duration_days, bool) or not isinstance(duration_days, int) or duration_days < 1:
        raise ValidationError("Borrowing duration must be a positive integer (>= 1 day).")
    issued_dt = parse_iso_datetime(issued_at_iso)
    return (issued_dt + timedelta(days=duration_days)).isoformat()


def evaluate_due_status(
    due_at_iso: Optional[str],
    reference_time: Optional[datetime] = None,
) -> dict[str, Any]:
    """
    Evaluate due date status against UTC calendar dates:
    - ON_TIME: > 2 days remaining
    - DUE_SOON: 1-2 days remaining
    - DUE_TODAY: current UTC date matches due date
    - OVERDUE: due date has passed
    """
    if not due_at_iso:
        return {
            "due_at": None,
            "due_date": None,
            "status": DUE_STATUS_ON_TIME,
            "days_remaining": None,
            "overdue_days": 0,
            "days_delta": None,
        }

    ref_dt = (
        reference_time.replace(tzinfo=timezone.utc)
        if reference_time and reference_time.tzinfo is None
        else reference_time.astimezone(timezone.utc)
        if reference_time
        else datetime.now(timezone.utc)
    )
    due_dt = parse_iso_datetime(due_at_iso)
    days_delta = (due_dt.date() - ref_dt.date()).days

    if days_delta > DUE_SOON_THRESHOLD_DAYS:
        status = DUE_STATUS_ON_TIME
        days_remaining = days_delta
        overdue_days = 0
    elif days_delta >= 1:
        status = DUE_STATUS_DUE_SOON
        days_remaining = days_delta
        overdue_days = 0
    elif days_delta == 0:
        status = DUE_STATUS_DUE_TODAY
        days_remaining = 0
        overdue_days = 0
    else:
        status = DUE_STATUS_OVERDUE
        days_remaining = 0
        overdue_days = abs(days_delta)

    return {
        "due_at": due_dt.isoformat(),
        "due_date": due_dt.date().isoformat(),
        "status": status,
        "days_remaining": days_remaining,
        "overdue_days": overdue_days,
        "days_delta": days_delta,
    }


def _synchronized(method: F) -> F:
    """Serialize access to shared LibraryService state using its reentrant lock."""

    @functools.wraps(method)
    def wrapper(self: LibraryService, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper  # type: ignore[return-value]


class LibraryService:
    """
    Facade & orchestrator for LIBRARY FLOW operations with automatic JSON persistence.
    """

    def __init__(
        self,
        store_path: str | Path = DEFAULT_DATA_FILE,
        borrow_duration_days: int = DEFAULT_BORROW_DURATION_DAYS,
    ) -> None:
        if (
            isinstance(borrow_duration_days, bool)
            or not isinstance(borrow_duration_days, int)
            or borrow_duration_days < 1
        ):
            raise ValidationError("Borrowing duration must be a positive integer (>= 1 day).")
        self._lock = threading.RLock()
        self.borrow_duration_days = borrow_duration_days
        self.store = JsonStore(store_path)
        self.books = BookService()
        self.students = StudentService()
        self.waiting_lists = WaitingListService(POLICY_FIFO)
        self.undo_stack = Stack()

        self.requests: list[dict[str, Any]] = []
        self.active_allocations: list[dict[str, Any]] = []
        self.transactions: list[dict[str, Any]] = []
        self.notifications: list[dict[str, Any]] = []
        self.reminder_history: list[dict[str, Any]] = []
        self.users: list[dict[str, Any]] = []
        self.student_preferences: dict[str, dict[str, Any]] = {}
        self.book_ratings: list[dict[str, Any]] = []
        self.scenarios: list[dict[str, Any]] = []
        self.simulation_records: list[dict[str, Any]] = []

        self.meta: dict[str, Any] = {
            "active_policy": POLICY_FIFO,
            "tick_counter": 0,
            "request_seq": 0,
            "allocation_seq": 0,
            "tx_seq": 0,
            "notification_seq": 0,
            "reminder_seq": 0,
            "user_seq": 0,
            "last_reminder_run_at": None,
            "sim_seq": 0,
            "scenario_seq": 0,
        }
        self.load()

    @property
    def state_lock(self) -> threading.RLock:
        """Shared reentrant lock protecting all LibraryService and persisted state."""
        return self._lock

    # ------------------------------------------------------------------
    # Persistence Lifecycle
    # ------------------------------------------------------------------
    @_synchronized
    def load(self) -> None:
        """Load persisted JSON state and reconstruct all in-memory DSA structures."""
        state = self.store.load()
        self.meta = dict(state["meta"])
        policy = self.meta.get("active_policy", POLICY_FIFO)
        if policy not in VALID_POLICIES:
            policy = POLICY_FIFO
            self.meta["active_policy"] = policy

        tick = int(self.meta.get("tick_counter", 0))
        self.books.load_books(state["books"])
        self.students.load_students(state["students"])
        self.requests = [dict(r) for r in state["requests"]]
        self.active_allocations = [
            self._normalize_allocation_due_date(dict(a)) for a in state["active_allocations"]
        ]
        self.transactions = [dict(t) for t in state["transactions"]]
        self.notifications = [dict(n) for n in state.get("notifications", [])]
        self.reminder_history = [dict(r) for r in state.get("reminder_history", [])]
        self.users = [dict(u) for u in state.get("users", [])]
        self.student_preferences = {
            sid: {
                "preferred_categories": list(pref.get("preferred_categories") or []),
                "interest_keywords": list(pref.get("interest_keywords") or []),
                "preferred_difficulty": pref.get("preferred_difficulty"),
                "favorite_book_ids": list(pref.get("favorite_book_ids") or []),
                "recent_searches": list(pref.get("recent_searches") or []),
                "updated_at": pref.get("updated_at"),
            }
            for sid, pref in (state.get("student_preferences") or {}).items()
        }
        self.book_ratings = [dict(r) for r in state.get("book_ratings", [])]
        self.scenarios = [dict(sc) for sc in state.get("scenarios", [])]
        self.simulation_records = [dict(s) for s in state["simulation_records"]]

        self.waiting_lists.load_all(state["waiting_lists"], policy=policy, current_tick=tick)

        self.undo_stack.clear()
        for tx in state["undo_stack"]:
            self.undo_stack.push(dict(tx))

    @_synchronized
    def save(self) -> None:
        """Persist all DSA-backed records and metadata atomically to JSON."""
        tick = int(self.meta.get("tick_counter", 0))
        # Stack.to_list() is top-to-bottom; reverse so load() pushes bottom-to-top
        undo_bottom_to_top = list(reversed(self.undo_stack.to_list()))
        state = {
            "books": self.books.export_books(),
            "students": self.students.export_students(),
            "requests": [dict(r) for r in self.requests],
            "active_allocations": [dict(a) for a in self.active_allocations],
            "waiting_lists": self.waiting_lists.export_all(current_tick=tick),
            "transactions": [dict(t) for t in self.transactions],
            "undo_stack": [dict(t) for t in undo_bottom_to_top],
            "notifications": [dict(n) for n in self.notifications],
            "reminder_history": [dict(r) for r in self.reminder_history],
            "users": [dict(u) for u in self.users],
            "student_preferences": {
                sid: {
                    "preferred_categories": list(pref.get("preferred_categories") or []),
                    "interest_keywords": list(pref.get("interest_keywords") or []),
                    "preferred_difficulty": pref.get("preferred_difficulty"),
                    "favorite_book_ids": list(pref.get("favorite_book_ids") or []),
                    "recent_searches": list(pref.get("recent_searches") or []),
                    "updated_at": pref.get("updated_at"),
                }
                for sid, pref in self.student_preferences.items()
            },
            "book_ratings": [dict(r) for r in self.book_ratings],
            "scenarios": [dict(sc) for sc in self.scenarios],
            "simulation_records": [dict(s) for s in self.simulation_records],
            "meta": dict(self.meta),
        }
        self.store.save(state)

    @_synchronized
    def reset_all(self) -> None:
        """Reset library data and persisted storage while preserving ADMIN accounts."""
        preserved_admins = [
            dict(u) for u in self.users if u.get("role") == "ADMIN"
        ]
        preserved_user_seq = int(self.meta.get("user_seq", 0))
        self.store.reset()
        self.load()
        if preserved_admins:
            self.users = preserved_admins
            self.meta["user_seq"] = preserved_user_seq
            self.save()

    def _normalize_allocation_due_date(self, alloc: dict[str, Any]) -> dict[str, Any]:
        """Ensure legacy active allocation records without due_at remain trackable."""
        if not alloc.get("due_at") and alloc.get("allocated_at"):
            try:
                alloc["due_at"] = compute_due_date_iso(
                    alloc["allocated_at"], self.borrow_duration_days
                )
            except (ValueError, TypeError):
                alloc["due_at"] = None
        return alloc

    def build_due_metadata(
        self,
        alloc: dict[str, Any],
        reference_time: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Compute due date and status metadata for an allocation record."""
        due_at = alloc.get("due_at")
        if not due_at and alloc.get("allocated_at"):
            try:
                due_at = compute_due_date_iso(alloc["allocated_at"], self.borrow_duration_days)
            except (ValueError, TypeError):
                due_at = None
        return evaluate_due_status(due_at, reference_time=reference_time)

    # ------------------------------------------------------------------
    # ID & Tick Helpers
    # ------------------------------------------------------------------
    def _next_tick(self) -> int:
        self.meta["tick_counter"] = int(self.meta.get("tick_counter", 0)) + 1
        return self.meta["tick_counter"]

    def _next_request_id(self) -> str:
        self.meta["request_seq"] = int(self.meta.get("request_seq", 0)) + 1
        return f"REQ-{self.meta['request_seq']:04d}"

    def _next_allocation_id(self) -> str:
        self.meta["allocation_seq"] = int(self.meta.get("allocation_seq", 0)) + 1
        return f"ALLOC-{self.meta['allocation_seq']:04d}"

    def _next_tx_id(self) -> str:
        self.meta["tx_seq"] = int(self.meta.get("tx_seq", 0)) + 1
        return f"TX-{self.meta['tx_seq']:04d}"

    def _next_sim_id(self) -> str:
        self.meta["sim_seq"] = int(self.meta.get("sim_seq", 0)) + 1
        return f"SIM-{self.meta['sim_seq']:04d}"

    def _next_notification_id(self) -> str:
        self.meta["notification_seq"] = int(self.meta.get("notification_seq", 0)) + 1
        return f"NOTIF-{self.meta['notification_seq']:04d}"

    def _next_reminder_id(self) -> str:
        self.meta["reminder_seq"] = int(self.meta.get("reminder_seq", 0)) + 1
        return f"REM-{self.meta['reminder_seq']:04d}"

    def _next_user_id(self) -> str:
        self.meta["user_seq"] = int(self.meta.get("user_seq", 0)) + 1
        return f"USR-{self.meta['user_seq']:04d}"

    # ------------------------------------------------------------------
    # Policy Management
    # ------------------------------------------------------------------
    @_synchronized
    def get_policy(self) -> str:
        return self.waiting_lists.policy

    @_synchronized
    def set_policy(self, policy: str) -> str:
        """Switch allocation strategy and persist the change."""
        tick = int(self.meta.get("tick_counter", 0))
        self.waiting_lists.set_policy(policy, current_tick=tick)
        self.meta["active_policy"] = policy
        self.save()
        return policy

    # ------------------------------------------------------------------
    # Book Management (delegates to BookService + persists)
    # ------------------------------------------------------------------
    @_synchronized
    def add_book(
        self,
        book_id: str,
        title: str,
        author: str,
        category: str,
        total_copies: int,
        *,
        description: Optional[str] = None,
        tags: Optional[Any] = None,
        difficulty: Optional[str] = None,
        published_year: Optional[Any] = None,
    ) -> dict[str, Any]:
        book = self.books.add_book(
            book_id,
            title,
            author,
            category,
            total_copies,
            description=description,
            tags=tags,
            difficulty=difficulty,
            published_year=published_year,
        )
        self.save()
        return book

    @_synchronized
    def update_book(
        self,
        book_id: str,
        title: Optional[str] = None,
        author: Optional[str] = None,
        category: Optional[str] = None,
        total_copies: Optional[int] = None,
        *,
        description: Any = _UNSET,
        tags: Any = _UNSET,
        difficulty: Any = _UNSET,
        published_year: Any = _UNSET,
    ) -> dict[str, Any]:
        book = self.books.update_book(
            book_id,
            title,
            author,
            category,
            total_copies,
            description=description,
            tags=tags,
            difficulty=difficulty,
            published_year=published_year,
        )
        self.save()
        return book

    @_synchronized
    def delete_book(self, book_id: str) -> dict[str, Any]:
        clean_id = str(book_id).strip()
        waiting = self.waiting_lists.get_waiting_list(
            clean_id, current_tick=int(self.meta.get("tick_counter", 0))
        )
        if waiting:
            raise ConflictError(
                f"Cannot delete book '{clean_id}'; {len(waiting)} student(s) are on its waiting list."
            )
        removed = self.books.delete_book(clean_id)
        self.waiting_lists.remove_book_queue(clean_id)

        # Prune undo-stack entries referencing the deleted book while preserving
        # the exact relative LIFO order of remaining transactions via a helper Stack.
        preserved_stack = Stack()
        while not self.undo_stack.is_empty():
            tx = self.undo_stack.pop()
            if tx.get("book_id") != clean_id:
                preserved_stack.push(tx)
        while not preserved_stack.is_empty():
            self.undo_stack.push(preserved_stack.pop())

        # Clean up any favorites or ratings referencing the deleted book
        for pref in self.student_preferences.values():
            favs = pref.get("favorite_book_ids") or []
            if clean_id in favs:
                pref["favorite_book_ids"] = [bid for bid in favs if bid != clean_id]
        self.book_ratings = [
            r for r in self.book_ratings if r.get("book_id") != clean_id
        ]

        self.save()
        return removed

    @_synchronized
    def get_book(self, book_id: str) -> dict[str, Any]:
        return self.books.get_book(book_id)

    @_synchronized
    def search_book_binary(self, book_id: str) -> Optional[dict[str, Any]]:
        return self.books.search_by_id_binary(book_id)

    @_synchronized
    def search_books(self, query: str = "") -> list[dict[str, Any]]:
        return self.books.search_books(query)

    @_synchronized
    def list_books(
        self,
        sort_by: str = "book_id",
        reverse: bool = False,
        algorithm: str = "merge",
    ) -> list[dict[str, Any]]:
        return self.books.list_books(sort_by=sort_by, reverse=reverse, algorithm=algorithm)

    @_synchronized
    def get_books_by_demand(self) -> list[dict[str, Any]]:
        return self.books.get_books_by_demand()

    @_synchronized
    def lookup_book_by_scan(self, payload: Any, source: str = "qr") -> dict[str, Any]:
        """
        Parse and validate a scanned QR code (or manual book-ID fallback) and look up
        the matching book in existing inventory without mutating any state.
        """
        parsed = parse_book_scan_payload(payload, source=source)
        book_id = parsed["book_id"]

        book = self.books.book_index.get(book_id)
        if book is None:
            raise NotFoundError(
                f"Book '{book_id}' is not registered in the library inventory."
            )

        tick = int(self.meta.get("tick_counter", 0))
        waiting_entries = self.waiting_lists.get_waiting_list(book_id, current_tick=tick)
        total_copies = int(book["total_copies"])
        available_copies = int(book["available_copies"])
        issued_copies = max(0, total_copies - available_copies)

        if available_copies == 0:
            availability_status = "Exhausted"
        elif available_copies == 1 and total_copies > 1:
            availability_status = "Low Stock"
        else:
            availability_status = "Available"

        return {
            "registered": True,
            "book_id": book["book_id"],
            "format": parsed["format"],
            "source": source,
            "raw_payload": parsed["raw_payload"],
            "book": {
                **dict(book),
                "issued_copies": issued_copies,
                "waiting_count": len(waiting_entries),
                "availability_status": availability_status,
            },
        }

    @_synchronized
    def issue_book_by_scan(
        self,
        payload: Any,
        student_id: Any,
        source: str = "qr",
    ) -> dict[str, Any]:
        """
        Issue a registered available book to an existing student from a QR scan
        (or manual fallback) using existing validation, allocation, transaction,
        and Undo Stack mechanisms. Never waitlists unavailable books.
        """
        parsed = parse_book_scan_payload(payload, source=source)
        book_id = parsed["book_id"]

        if not isinstance(student_id, str):
            raise ValidationError("Student ID must be a string.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in student_id):
            raise ValidationError("Student ID contains invalid control characters.")
        clean_student_id = student_id.strip()
        if not clean_student_id:
            raise ValidationError("Student ID is required in Issue mode.")

        student = self.students.get_student(clean_student_id)
        book = self.books.get_book_ref(book_id)

        if self._has_active_allocation(clean_student_id, book_id):
            raise DuplicateError(
                f"Student '{clean_student_id}' already has an active allocation for '{book_id}'."
            )

        if int(book["available_copies"]) < 1:
            raise ConflictError(
                f"Book '{book_id}' is currently unavailable (0/{book['total_copies']} copies available) and cannot be issued."
            )

        issue_result = self.request_book(student_id=clean_student_id, book_id=book_id)
        updated_book = self.books.get_book(book_id)
        tick = int(self.meta.get("tick_counter", 0))
        waiting_count = len(self.waiting_lists.get_waiting_list(book_id, current_tick=tick))
        due_info = self.build_due_metadata(issue_result["allocation"])

        return {
            "action": "ISSUE",
            "book_id": updated_book["book_id"],
            "format": parsed["format"],
            "source": source,
            "raw_payload": parsed["raw_payload"],
            "borrow_duration_days": self.borrow_duration_days,
            "due_at": due_info["due_at"],
            "due_date": due_info["due_date"],
            "due_status": due_info["status"],
            "student": {
                "student_id": student["student_id"],
                "name": student["name"],
                "department": student["department"],
                "borrowing_limit": student["borrowing_limit"],
                "borrowed_count": self._active_borrow_count(clean_student_id),
            },
            "book": {
                **updated_book,
                "issued_copies": max(
                    0, int(updated_book["total_copies"]) - int(updated_book["available_copies"])
                ),
                "waiting_count": waiting_count,
            },
            "request": issue_result["request"],
            "allocation": issue_result["allocation"],
            "transaction": issue_result["transaction"],
        }

    @_synchronized
    def return_book_by_scan(
        self,
        payload: Any,
        student_id: Any = None,
        source: str = "qr",
    ) -> dict[str, Any]:
        """
        Return an actively issued book from a QR scan (or manual fallback) using
        existing return, reallocation, transaction, and Undo Stack mechanisms.
        """
        parsed = parse_book_scan_payload(payload, source=source)
        book_id = parsed["book_id"]

        self.books.get_book_ref(book_id)
        active_allocs = self.get_active_allocations(book_id=book_id)
        if not active_allocs:
            raise ConflictError(
                f"Book '{book_id}' is not currently issued."
            )

        clean_student_id: Optional[str] = None
        if student_id is not None:
            if not isinstance(student_id, str):
                raise ValidationError("Student ID must be a string.")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in student_id):
                raise ValidationError("Student ID contains invalid control characters.")
            stripped = student_id.strip()
            if stripped:
                clean_student_id = stripped

        if clean_student_id is None:
            if len(active_allocs) == 1:
                clean_student_id = active_allocs[0]["student_id"]
            else:
                raise ConflictError(
                    f"Multiple copies of book '{book_id}' are currently issued; specify the returning student ID.",
                    details={
                        "requires_student_selection": True,
                        "active_borrowers": [
                            {
                                "student_id": alloc["student_id"],
                                "allocation_id": alloc["allocation_id"],
                                "allocated_at": alloc["allocated_at"],
                            }
                            for alloc in active_allocs
                        ],
                    },
                )

        return_result = self.return_book(student_id=clean_student_id, book_id=book_id)
        returning_student = self.students.get_student(clean_student_id)
        updated_book = self.books.get_book(book_id)
        tick = int(self.meta.get("tick_counter", 0))
        waiting_count = len(self.waiting_lists.get_waiting_list(book_id, current_tick=tick))
        reallocated_to = return_result.get("reallocated_to")

        return {
            "action": "RETURN",
            "book_id": updated_book["book_id"],
            "format": parsed["format"],
            "source": source,
            "raw_payload": parsed["raw_payload"],
            "due_at": return_result["transaction"].get("due_at"),
            "returned_at": return_result["transaction"].get("returned_at"),
            "return_status": return_result["transaction"].get("return_status"),
            "overdue_days": return_result["transaction"].get("overdue_days", 0),
            "student": {
                "student_id": returning_student["student_id"],
                "name": returning_student["name"],
            },
            "book": {
                **updated_book,
                "issued_copies": max(
                    0, int(updated_book["total_copies"]) - int(updated_book["available_copies"])
                ),
                "waiting_count": waiting_count,
            },
            "returned_allocation": return_result["returned_allocation"],
            "reallocated_to": (
                {
                    "allocation_id": reallocated_to["allocation_id"],
                    "student_id": reallocated_to["student_id"],
                    "policy_used": reallocated_to.get("policy_used"),
                }
                if reallocated_to
                else None
            ),
            "available_copies": return_result["available_copies"],
            "transaction": return_result["transaction"],
        }

    # ------------------------------------------------------------------
    # Student Management (delegates to StudentService + persists)
    # ------------------------------------------------------------------
    @_synchronized
    def register_student(
        self,
        student_id: str,
        name: str,
        department: str,
        borrowing_limit: int = DEFAULT_BORROWING_LIMIT,
        priority: int = DEFAULT_STUDENT_PRIORITY,
        email: Optional[str] = None,
    ) -> dict[str, Any]:
        student = self.students.register_student(
            student_id, name, department, borrowing_limit, priority, email=email
        )
        self.save()
        return student

    @_synchronized
    def update_student_email(
        self,
        student_id: str,
        email: Optional[str],
    ) -> dict[str, Any]:
        student = self.students.update_student_email(student_id, email)
        self.save()
        return student

    @_synchronized
    def get_student(self, student_id: str) -> dict[str, Any]:
        return self.students.get_student(student_id)

    @_synchronized
    def search_students(
        self,
        query: str = "",
        department: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        return self.students.search_students(query=query, department=department)

    @_synchronized
    def list_students(self) -> list[dict[str, Any]]:
        return self.students.list_students()

    # ------------------------------------------------------------------
    # Allocation & Request Helpers
    # ------------------------------------------------------------------
    @_synchronized
    def get_active_allocations(
        self,
        student_id: Optional[str] = None,
        book_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        def matches(alloc: dict[str, Any]) -> bool:
            if student_id is not None and alloc["student_id"] != student_id:
                return False
            if book_id is not None and alloc["book_id"] != book_id:
                return False
            return True

        return [dict(a) for a in linear_search_all(self.active_allocations, predicate=matches)]

    def _active_borrow_count(self, student_id: str) -> int:
        return len(self.get_active_allocations(student_id=student_id))

    def _has_active_allocation(self, student_id: str, book_id: str) -> bool:
        found = linear_search_item(
            self.active_allocations,
            predicate=lambda a: a["student_id"] == student_id and a["book_id"] == book_id,
        )
        return found is not None

    def _find_request_ref(self, request_id: str) -> Optional[dict[str, Any]]:
        return linear_search_item(
            self.requests,
            request_id,
            key=lambda r: r["request_id"],
        )

    def _is_student_eligible_for_reallocation(self, entry: dict[str, Any]) -> bool:
        student_id = entry["student_id"]
        book_id = entry["book_id"]
        try:
            student = self.students.get_student(student_id)
        except NotFoundError:
            return False
        if self._has_active_allocation(student_id, book_id):
            return False
        return self._active_borrow_count(student_id) < student["borrowing_limit"]

    # ------------------------------------------------------------------
    # Book Request & Automatic Allocation / Waitlisting
    # ------------------------------------------------------------------
    @_synchronized
    def request_book(self, student_id: str, book_id: str) -> dict[str, Any]:
        """
        Process a student's book request:
        1. Validate student & book exist.
        2. Reject duplicate active allocations or duplicate waiting list entries.
        3. Enforce student borrowing limit.
        4. Allocate immediately if available, else place on the book's waiting list.
        5. Record reversible transaction onto the manual Undo Stack & save JSON.
        """
        clean_student_id = str(student_id).strip()
        clean_book_id = str(book_id).strip()

        student = self.students.get_student(clean_student_id)
        book = self.books.get_book_ref(clean_book_id)

        if self._has_active_allocation(clean_student_id, clean_book_id):
            raise DuplicateError(
                f"Student '{clean_student_id}' already has an active allocation for '{clean_book_id}'."
            )

        if self.waiting_lists.is_waiting(clean_book_id, clean_student_id):
            raise DuplicateError(
                f"Student '{clean_student_id}' is already on the waiting list for '{clean_book_id}'."
            )

        active_count = self._active_borrow_count(clean_student_id)
        if active_count >= student["borrowing_limit"]:
            raise BorrowingLimitError(
                f"Student '{clean_student_id}' has reached borrowing limit "
                f"({active_count}/{student['borrowing_limit']})."
            )

        tick = self._next_tick()
        now = _utc_now()
        request_id = self._next_request_id()
        book["request_count"] += 1

        if book["available_copies"] > 0:
            book["available_copies"] -= 1
            allocation_id = self._next_allocation_id()
            due_at = compute_due_date_iso(now, self.borrow_duration_days)

            request_record: dict[str, Any] = {
                "request_id": request_id,
                "student_id": clean_student_id,
                "book_id": clean_book_id,
                "status": STATUS_ALLOCATED,
                "priority": student["priority"],
                "created_tick": tick,
                "allocated_tick": tick,
                "returned_tick": None,
                "wait_ticks": 0,
                "due_at": due_at,
                "created_at": now,
                "updated_at": now,
            }
            allocation_record: dict[str, Any] = {
                "allocation_id": allocation_id,
                "request_id": request_id,
                "student_id": clean_student_id,
                "book_id": clean_book_id,
                "allocated_tick": tick,
                "allocated_at": now,
                "due_at": due_at,
                "policy_used": self.get_policy(),
            }
            self.requests.append(request_record)
            self.active_allocations.append(allocation_record)

            tx_record: dict[str, Any] = {
                "tx_id": self._next_tx_id(),
                "type": TX_ISSUE,
                "student_id": clean_student_id,
                "book_id": clean_book_id,
                "request_id": request_id,
                "allocation_id": allocation_id,
                "due_at": due_at,
                "tick": tick,
                "timestamp": now,
                "policy": self.get_policy(),
                "details": f"Issued '{book['title']}' to {student['name']}.",
            }
            self.transactions.append(tx_record)
            self.undo_stack.push(dict(tx_record))
            self.save()

            return {
                "status": STATUS_ALLOCATED,
                "request": dict(request_record),
                "allocation": dict(allocation_record),
                "transaction": dict(tx_record),
                "waiting_position": None,
            }

        # No copies available -> add to waiting list
        request_record = {
            "request_id": request_id,
            "student_id": clean_student_id,
            "book_id": clean_book_id,
            "status": STATUS_WAITING,
            "priority": student["priority"],
            "created_tick": tick,
            "allocated_tick": None,
            "returned_tick": None,
            "wait_ticks": None,
            "due_at": None,
            "created_at": now,
            "updated_at": now,
        }
        waiting_entry = {
            "request_id": request_id,
            "book_id": clean_book_id,
            "student_id": clean_student_id,
            "student_name": student["name"],
            "department": student["department"],
            "base_priority": student["priority"],
            "enqueue_tick": tick,
            "created_at": now,
        }
        stored_entry = self.waiting_lists.enqueue(
            clean_book_id, waiting_entry, current_tick=tick
        )
        self.requests.append(request_record)
        position = self.waiting_lists.get_waiting_position(
            clean_book_id, clean_student_id, current_tick=tick
        )

        tx_record = {
            "tx_id": self._next_tx_id(),
            "type": TX_WAITLIST,
            "student_id": clean_student_id,
            "book_id": clean_book_id,
            "request_id": request_id,
            "waiting_entry": stored_entry,
            "tick": tick,
            "timestamp": now,
            "policy": self.get_policy(),
            "details": (
                f"Waitlisted {student['name']} for '{book['title']}' at position #{position}."
            ),
        }
        self.transactions.append(tx_record)
        self.undo_stack.push(dict(tx_record))
        self.save()

        return {
            "status": STATUS_WAITING,
            "request": dict(request_record),
            "allocation": None,
            "transaction": dict(tx_record),
            "waiting_position": position,
        }

    # ------------------------------------------------------------------
    # Book Return & Automatic Reallocation
    # ------------------------------------------------------------------
    @_synchronized
    def return_book(self, student_id: str, book_id: str) -> dict[str, Any]:
        """
        Return a borrowed copy and automatically reallocate it to the next eligible
        waiting student according to the active allocation policy.
        """
        clean_student_id = str(student_id).strip()
        clean_book_id = str(book_id).strip()

        student = self.students.get_student(clean_student_id)
        book = self.books.get_book_ref(clean_book_id)

        alloc_idx = -1
        for idx, alloc in enumerate(self.active_allocations):
            if alloc["student_id"] == clean_student_id and alloc["book_id"] == clean_book_id:
                alloc_idx = idx
                break
        if alloc_idx == -1:
            raise NotFoundError(
                f"No active allocation found for student '{clean_student_id}' and book '{clean_book_id}'."
            )

        returned_allocation = dict(self.active_allocations.pop(alloc_idx))
        self._normalize_allocation_due_date(returned_allocation)
        tick = self._next_tick()
        now = _utc_now()
        orig_due_at = returned_allocation.get("due_at")
        return_eval = evaluate_due_status(orig_due_at, reference_time=parse_iso_datetime(now))
        is_overdue_return = orig_due_at is not None and return_eval["status"] == DUE_STATUS_OVERDUE
        return_status = DUE_STATUS_OVERDUE if is_overdue_return else DUE_STATUS_ON_TIME
        returned_overdue_days = int(return_eval["overdue_days"]) if is_overdue_return else 0
        returned_on_time = not is_overdue_return

        returned_req = self._find_request_ref(returned_allocation["request_id"])
        prev_returned_req_state: Optional[dict[str, Any]] = None
        if returned_req is not None:
            prev_returned_req_state = {
                "status": returned_req["status"],
                "returned_tick": returned_req["returned_tick"],
                "returned_at": returned_req.get("returned_at"),
                "return_status": returned_req.get("return_status"),
                "overdue_days": returned_req.get("overdue_days"),
                "due_at": returned_req.get("due_at"),
                "updated_at": returned_req["updated_at"],
            }
            returned_req["status"] = STATUS_RETURNED
            returned_req["returned_tick"] = tick
            returned_req["returned_at"] = now
            returned_req["return_status"] = return_status
            returned_req["overdue_days"] = returned_overdue_days
            if orig_due_at and not returned_req.get("due_at"):
                returned_req["due_at"] = orig_due_at
            returned_req["updated_at"] = now

        book["available_copies"] += 1

        # Check waiting list for automatic reallocation
        next_waiting = self.waiting_lists.pop_next_eligible(
            clean_book_id,
            is_eligible_fn=self._is_student_eligible_for_reallocation,
            current_tick=tick,
        )

        reallocation_info: Optional[dict[str, Any]] = None
        if next_waiting is not None:
            book["available_copies"] -= 1
            new_alloc_id = self._next_allocation_id()
            wait_ticks = max(0, tick - next_waiting["enqueue_tick"])
            realloc_due_at = compute_due_date_iso(now, self.borrow_duration_days)

            waiting_req = self._find_request_ref(next_waiting["request_id"])
            prev_waiting_req_state: Optional[dict[str, Any]] = None
            if waiting_req is not None:
                prev_waiting_req_state = {
                    "status": waiting_req["status"],
                    "allocated_tick": waiting_req["allocated_tick"],
                    "wait_ticks": waiting_req["wait_ticks"],
                    "due_at": waiting_req.get("due_at"),
                    "updated_at": waiting_req["updated_at"],
                }
                waiting_req["status"] = STATUS_ALLOCATED
                waiting_req["allocated_tick"] = tick
                waiting_req["wait_ticks"] = wait_ticks
                waiting_req["due_at"] = realloc_due_at
                waiting_req["updated_at"] = now

            new_allocation = {
                "allocation_id": new_alloc_id,
                "request_id": next_waiting["request_id"],
                "student_id": next_waiting["student_id"],
                "book_id": clean_book_id,
                "allocated_tick": tick,
                "allocated_at": now,
                "due_at": realloc_due_at,
                "policy_used": self.get_policy(),
            }
            self.active_allocations.append(new_allocation)
            reallocation_info = {
                "allocation": new_allocation,
                "waiting_entry": next_waiting,
                "wait_ticks": wait_ticks,
                "prev_request_state": prev_waiting_req_state,
            }

        details = f"{student['name']} returned '{book['title']}'."
        if is_overdue_return:
            details += f" Returned overdue by {returned_overdue_days} day(s)."
        if reallocation_info is not None:
            reallocated_student_id = reallocation_info["allocation"]["student_id"]
            details += f" Automatically reallocated to '{reallocated_student_id}' ({self.get_policy()})."

        tx_record: dict[str, Any] = {
            "tx_id": self._next_tx_id(),
            "type": TX_RETURN,
            "student_id": clean_student_id,
            "book_id": clean_book_id,
            "request_id": returned_allocation["request_id"],
            "returned_allocation": returned_allocation,
            "prev_returned_req_state": prev_returned_req_state,
            "due_at": orig_due_at,
            "returned_at": now,
            "returned_on_time": returned_on_time,
            "return_status": return_status,
            "overdue_days": returned_overdue_days,
            "reallocated_to": reallocation_info,
            "tick": tick,
            "timestamp": now,
            "policy": self.get_policy(),
            "details": details,
        }
        self.transactions.append(tx_record)
        self.undo_stack.push(dict(tx_record))
        self.save()

        return {
            "returned_allocation": dict(returned_allocation),
            "reallocated_to": dict(reallocation_info["allocation"]) if reallocation_info else None,
            "available_copies": book["available_copies"],
            "transaction": dict(tx_record),
        }

    # ------------------------------------------------------------------
    # Transaction Stack Undo
    # ------------------------------------------------------------------
    @_synchronized
    def undo_last_transaction(self) -> dict[str, Any]:
        """
        Undo the most recent supported transaction from the manual LIFO Stack
        after validating all inventory, allocation, and waiting-list invariants.
        """
        if self.undo_stack.is_empty():
            raise EmptyUndoStackError("No transactions available to undo.")

        tx = self.undo_stack.peek()
        tx_type = tx["type"]
        book_id = tx["book_id"]

        if tx_type == TX_ISSUE:
            book = self.books.get_book_ref(book_id)
            alloc_id = tx["allocation_id"]
            alloc_idx = next(
                (i for i, a in enumerate(self.active_allocations) if a["allocation_id"] == alloc_id),
                -1,
            )
            if alloc_idx == -1:
                raise ConflictError("Cannot undo ISSUE: allocation is no longer active.")
            if book["available_copies"] >= book["total_copies"]:
                raise ConflictError("Cannot undo ISSUE: book availability already at total copies.")

            self.undo_stack.pop()
            self.active_allocations.pop(alloc_idx)
            self.notifications = [
                n for n in self.notifications if n.get("allocation_id") != alloc_id
            ]
            book["available_copies"] += 1
            book["request_count"] = max(0, book["request_count"] - 1)
            req = self._find_request_ref(tx["request_id"])
            if req is not None:
                req["status"] = STATUS_CANCELLED
                req["due_at"] = None
                req["updated_at"] = _utc_now()

        elif tx_type == TX_WAITLIST:
            book = self.books.get_book_ref(book_id)
            student_id = tx["student_id"]
            if not self.waiting_lists.is_waiting(book_id, student_id):
                raise ConflictError("Cannot undo WAITLIST: student is no longer in waiting list.")

            self.undo_stack.pop()
            self.waiting_lists.remove_student(book_id, student_id)
            book["request_count"] = max(0, book["request_count"] - 1)
            req = self._find_request_ref(tx["request_id"])
            if req is not None:
                req["status"] = STATUS_CANCELLED
                req["due_at"] = None
                req["updated_at"] = _utc_now()

        elif tx_type == TX_RETURN:
            book = self.books.get_book_ref(book_id)
            returned_alloc = tx["returned_allocation"]
            orig_student_id = returned_alloc["student_id"]
            orig_student = self.students.get_student(orig_student_id)

            if self._has_active_allocation(orig_student_id, book_id):
                raise ConflictError("Cannot undo RETURN: original borrower already holds this book.")

            reallocated = tx.get("reallocated_to")
            if reallocated is None:
                if book["available_copies"] < 1:
                    raise ConflictError("Cannot undo RETURN: no available copy to reclaim.")
                if self._active_borrow_count(orig_student_id) >= orig_student["borrowing_limit"]:
                    raise ConflictError(
                        "Cannot undo RETURN: original borrower is currently at borrowing limit."
                    )
                self.undo_stack.pop()
                book["available_copies"] -= 1
            else:
                realloc_alloc = reallocated["allocation"]
                realloc_idx = next(
                    (
                        i
                        for i, a in enumerate(self.active_allocations)
                        if a["allocation_id"] == realloc_alloc["allocation_id"]
                    ),
                    -1,
                )
                if realloc_idx == -1:
                    raise ConflictError(
                        "Cannot undo RETURN: auto-reallocated copy is no longer active."
                    )
                if self._active_borrow_count(orig_student_id) >= orig_student["borrowing_limit"]:
                    raise ConflictError(
                        "Cannot undo RETURN: original borrower is currently at borrowing limit."
                    )
                if self.waiting_lists.is_waiting(book_id, realloc_alloc["student_id"]):
                    raise ConflictError(
                        "Cannot undo RETURN: reallocated student is already waiting."
                    )

                self.undo_stack.pop()
                self.active_allocations.pop(realloc_idx)

                tick = int(self.meta.get("tick_counter", 0))
                self.waiting_lists.restore_front_for_undo(
                    book_id, reallocated["waiting_entry"], current_tick=tick
                )

                waiting_req = self._find_request_ref(realloc_alloc["request_id"])
                prev_wait_state = reallocated.get("prev_request_state")
                if waiting_req is not None and prev_wait_state is not None:
                    waiting_req["status"] = prev_wait_state["status"]
                    waiting_req["allocated_tick"] = prev_wait_state["allocated_tick"]
                    waiting_req["wait_ticks"] = prev_wait_state["wait_ticks"]
                    waiting_req["due_at"] = prev_wait_state.get("due_at")
                    waiting_req["updated_at"] = _utc_now()

            # Restore original borrower's active allocation & request status
            restored_alloc = self._normalize_allocation_due_date(dict(returned_alloc))
            self.active_allocations.append(restored_alloc)
            returned_req = self._find_request_ref(returned_alloc["request_id"])
            prev_ret_state = tx.get("prev_returned_req_state")
            if returned_req is not None and prev_ret_state is not None:
                returned_req["status"] = prev_ret_state["status"]
                returned_req["returned_tick"] = prev_ret_state["returned_tick"]
                if "returned_at" in prev_ret_state:
                    returned_req["returned_at"] = prev_ret_state["returned_at"]
                if "return_status" in prev_ret_state:
                    returned_req["return_status"] = prev_ret_state["return_status"]
                if "overdue_days" in prev_ret_state:
                    returned_req["overdue_days"] = prev_ret_state["overdue_days"]
                if "due_at" in prev_ret_state:
                    returned_req["due_at"] = prev_ret_state["due_at"]
                returned_req["updated_at"] = _utc_now()

        else:
            raise ValidationError(f"Unsupported transaction type for undo: {tx_type}")

        undo_log_entry = {
            "tx_id": self._next_tx_id(),
            "type": TX_UNDO,
            "undone_tx_id": tx["tx_id"],
            "undone_type": tx_type,
            "student_id": tx["student_id"],
            "book_id": book_id,
            "tick": int(self.meta.get("tick_counter", 0)),
            "timestamp": _utc_now(),
            "policy": self.get_policy(),
            "details": f"Undid {tx_type} ({tx['tx_id']}) on book '{book_id}'.",
        }
        self.transactions.append(undo_log_entry)
        self.save()
        return {
            "undone_transaction": dict(tx),
            "undo_record": undo_log_entry,
        }

    # ------------------------------------------------------------------
    # Waiting List, Request, Transaction & Simulation Read APIs
    # ------------------------------------------------------------------
    @_synchronized
    def get_waiting_list(self, book_id: str) -> list[dict[str, Any]]:
        self.books.get_book_ref(book_id)
        tick = int(self.meta.get("tick_counter", 0))
        return self.waiting_lists.get_waiting_list(book_id, current_tick=tick)

    @_synchronized
    def get_waiting_position(self, book_id: str, student_id: str) -> int:
        tick = int(self.meta.get("tick_counter", 0))
        return self.waiting_lists.get_waiting_position(book_id, student_id, current_tick=tick)

    @_synchronized
    def get_all_waiting_lists(self) -> dict[str, list[dict[str, Any]]]:
        tick = int(self.meta.get("tick_counter", 0))
        all_lists: dict[str, list[dict[str, Any]]] = {}
        for book in self.books.list_books():
            bid = book["book_id"]
            entries = self.waiting_lists.get_waiting_list(bid, current_tick=tick)
            if entries:
                all_lists[bid] = entries
        return all_lists

    @_synchronized
    def get_requests(
        self,
        status: Optional[str] = None,
        student_id: Optional[str] = None,
        book_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        def matches(req: dict[str, Any]) -> bool:
            if status is not None and req["status"] != status:
                return False
            if student_id is not None and req["student_id"] != student_id:
                return False
            if book_id is not None and req["book_id"] != book_id:
                return False
            return True

        return [dict(r) for r in linear_search_all(self.requests, predicate=matches)]

    @_synchronized
    def get_transactions(self, newest_first: bool = True) -> list[dict[str, Any]]:
        items = [dict(t) for t in self.transactions]
        return list(reversed(items)) if newest_first else items

    @_synchronized
    def collect_student_reading_tables(self, student_id: str) -> dict[str, Any]:
        """
        Build O(1) HashTable lookup sets of active, waitlisted, and returned book IDs
        strictly for a single student.
        """
        from dsa import HashTable

        active_ids = HashTable()
        waitlisted_ids = HashTable()
        returned_ids = HashTable()

        for alloc in self.active_allocations:
            if alloc.get("student_id") == student_id:
                active_ids.put(alloc["book_id"], True)

        for req in self.requests:
            if req.get("student_id") != student_id:
                continue
            bid = req["book_id"]
            st = req.get("status")
            if st == STATUS_WAITING:
                waitlisted_ids.put(bid, True)
            elif st == STATUS_RETURNED:
                returned_ids.put(bid, True)
            elif st == STATUS_ALLOCATED and not active_ids.contains(bid):
                active_ids.put(bid, True)

        for tx in self.transactions:
            if tx.get("student_id") == student_id and tx.get("type") == TX_RETURN:
                returned_ids.put(tx["book_id"], True)

        return {
            "active_ids": active_ids,
            "waitlisted_ids": waitlisted_ids,
            "returned_ids": returned_ids,
        }

    @_synchronized
    def get_undo_stack_items(self) -> list[dict[str, Any]]:
        """Return reversible transactions ordered from top of stack to bottom."""
        return [dict(t) for t in self.undo_stack.to_list()]

    @_synchronized
    def save_simulation_record(self, record: dict[str, Any]) -> dict[str, Any]:
        entry = {
            "sim_id": self._next_sim_id(),
            "created_at": _utc_now(),
            **record,
        }
        self.simulation_records.append(entry)
        self.save()
        return dict(entry)

    @_synchronized
    def get_simulation_records(self) -> list[dict[str, Any]]:
        return [dict(s) for s in reversed(self.simulation_records)]

    @_synchronized
    def get_due_date_records(
        self,
        student_id: Optional[str] = None,
        book_id: Optional[str] = None,
        status: Optional[str] = None,
        reference_time: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """
        Return enriched active borrowing records with due date statuses and
        returned transaction history, supporting student/book/status filters.
        """
        q_student = str(student_id).strip().lower() if student_id else ""
        q_book = str(book_id).strip().lower() if book_id else ""
        q_status = str(status).strip().upper() if status else ""

        status_rank = {
            DUE_STATUS_OVERDUE: 0,
            DUE_STATUS_DUE_TODAY: 1,
            DUE_STATUS_DUE_SOON: 2,
            DUE_STATUS_ON_TIME: 3,
        }

        summary = {
            "total_active": 0,
            "on_time_count": 0,
            "due_soon_count": 0,
            "due_today_count": 0,
            "overdue_count": 0,
            "borrow_duration_days": self.borrow_duration_days,
        }

        all_active_records: list[dict[str, Any]] = []
        for alloc in self.active_allocations:
            due_info = self.build_due_metadata(alloc, reference_time=reference_time)
            due_status = due_info["status"]

            summary["total_active"] += 1
            if due_status == DUE_STATUS_OVERDUE:
                summary["overdue_count"] += 1
            elif due_status == DUE_STATUS_DUE_TODAY:
                summary["due_today_count"] += 1
            elif due_status == DUE_STATUS_DUE_SOON:
                summary["due_soon_count"] += 1
            else:
                summary["on_time_count"] += 1

            try:
                student_name = self.students.get_student(alloc["student_id"])["name"]
            except NotFoundError:
                student_name = alloc["student_id"]

            book_rec = self.books.book_index.get(alloc["book_id"])
            book_title = book_rec["title"] if book_rec is not None else alloc["book_id"]
            book_author = book_rec["author"] if book_rec is not None else ""

            issue_at = alloc.get("allocated_at")
            issue_date = (
                parse_iso_datetime(issue_at).date().isoformat() if issue_at else None
            )

            all_active_records.append(
                {
                    "allocation_id": alloc["allocation_id"],
                    "request_id": alloc["request_id"],
                    "student_id": alloc["student_id"],
                    "student_name": student_name,
                    "book_id": alloc["book_id"],
                    "book_title": book_title,
                    "book_author": book_author,
                    "issue_date": issue_date,
                    "allocated_at": issue_at,
                    "due_date": due_info["due_date"],
                    "due_at": due_info["due_at"],
                    "days_remaining": due_info["days_remaining"],
                    "overdue_days": due_info["overdue_days"],
                    "status": due_status,
                    "policy_used": alloc.get("policy_used", self.get_policy()),
                }
            )

        sorted_active = merge_sort(
            all_active_records,
            key=lambda r: (
                status_rank.get(r["status"], 9),
                r["due_date"] or "9999-12-31",
                r["allocation_id"],
            ),
        )

        filtered_active: list[dict[str, Any]] = []
        for rec in sorted_active:
            if q_student and q_student not in rec["student_id"].lower() and q_student not in rec["student_name"].lower():
                continue
            if q_book and q_book not in rec["book_id"].lower() and q_book not in rec["book_title"].lower():
                continue
            if q_status:
                if q_status == "UPCOMING":
                    if rec["status"] not in (DUE_STATUS_DUE_TODAY, DUE_STATUS_DUE_SOON):
                        continue
                elif rec["status"] != q_status:
                    continue
            filtered_active.append(rec)

        returned_history: list[dict[str, Any]] = []
        for tx in reversed(self.transactions):
            if tx.get("type") != TX_RETURN:
                continue
            sid = tx.get("student_id", "")
            bid = tx.get("book_id", "")
            try:
                student_name = self.students.get_student(sid)["name"]
            except NotFoundError:
                student_name = sid
            book_rec = self.books.book_index.get(bid)
            book_title = book_rec["title"] if book_rec is not None else bid

            if q_student and q_student not in sid.lower() and q_student not in student_name.lower():
                continue
            if q_book and q_book not in bid.lower() and q_book not in book_title.lower():
                continue

            ret_alloc = tx.get("returned_allocation") or {}
            issue_at = ret_alloc.get("allocated_at")
            due_at = tx.get("due_at") or ret_alloc.get("due_at")
            if not due_at and issue_at:
                try:
                    due_at = compute_due_date_iso(issue_at, self.borrow_duration_days)
                except (ValueError, TypeError):
                    due_at = None

            returned_at = tx.get("returned_at") or tx.get("timestamp")
            ret_status = tx.get("return_status")
            overdue_days = int(tx.get("overdue_days", 0))
            if ret_status is None and due_at and returned_at:
                eval_ret = evaluate_due_status(due_at, reference_time=parse_iso_datetime(returned_at))
                if eval_ret["status"] == DUE_STATUS_OVERDUE:
                    ret_status = DUE_STATUS_OVERDUE
                    overdue_days = int(eval_ret["overdue_days"])
                else:
                    ret_status = DUE_STATUS_ON_TIME
                    overdue_days = 0
            elif ret_status is None:
                ret_status = DUE_STATUS_ON_TIME

            returned_history.append(
                {
                    "tx_id": tx.get("tx_id"),
                    "allocation_id": ret_alloc.get("allocation_id"),
                    "student_id": sid,
                    "student_name": student_name,
                    "book_id": bid,
                    "book_title": book_title,
                    "issue_date": parse_iso_datetime(issue_at).date().isoformat() if issue_at else None,
                    "due_date": parse_iso_datetime(due_at).date().isoformat() if due_at else None,
                    "due_at": due_at,
                    "returned_at": returned_at,
                    "return_date": parse_iso_datetime(returned_at).date().isoformat() if returned_at else None,
                    "return_status": ret_status,
                    "overdue_days": overdue_days,
                }
            )

        return {
            "summary": summary,
            "active_borrowings": filtered_active,
            "returned_transactions": returned_history,
        }
