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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from dsa import Stack
from dsa.searching import linear_search_all, linear_search_item
from persistence import DEFAULT_DATA_FILE, JsonStore
from services.book_service import BookService
from services.constants import (
    DEFAULT_BORROWING_LIMIT,
    DEFAULT_STUDENT_PRIORITY,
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

    def __init__(self, store_path: str | Path = DEFAULT_DATA_FILE) -> None:
        self._lock = threading.RLock()
        self.store = JsonStore(store_path)
        self.books = BookService()
        self.students = StudentService()
        self.waiting_lists = WaitingListService(POLICY_FIFO)
        self.undo_stack = Stack()

        self.requests: list[dict[str, Any]] = []
        self.active_allocations: list[dict[str, Any]] = []
        self.transactions: list[dict[str, Any]] = []
        self.scenarios: list[dict[str, Any]] = []
        self.simulation_records: list[dict[str, Any]] = []

        self.meta: dict[str, Any] = {
            "active_policy": POLICY_FIFO,
            "tick_counter": 0,
            "request_seq": 0,
            "allocation_seq": 0,
            "tx_seq": 0,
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
        self.active_allocations = [dict(a) for a in state["active_allocations"]]
        self.transactions = [dict(t) for t in state["transactions"]]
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
            "scenarios": [dict(sc) for sc in self.scenarios],
            "simulation_records": [dict(s) for s in self.simulation_records],
            "meta": dict(self.meta),
        }
        self.store.save(state)

    @_synchronized
    def reset_all(self) -> None:
        """Reset all library state and persisted storage."""
        self.store.reset()
        self.load()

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
    ) -> dict[str, Any]:
        book = self.books.add_book(book_id, title, author, category, total_copies)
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
    ) -> dict[str, Any]:
        book = self.books.update_book(book_id, title, author, category, total_copies)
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
    ) -> dict[str, Any]:
        student = self.students.register_student(
            student_id, name, department, borrowing_limit, priority
        )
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

        returned_allocation = self.active_allocations.pop(alloc_idx)
        tick = self._next_tick()
        now = _utc_now()

        returned_req = self._find_request_ref(returned_allocation["request_id"])
        prev_returned_req_state: Optional[dict[str, Any]] = None
        if returned_req is not None:
            prev_returned_req_state = {
                "status": returned_req["status"],
                "returned_tick": returned_req["returned_tick"],
                "updated_at": returned_req["updated_at"],
            }
            returned_req["status"] = STATUS_RETURNED
            returned_req["returned_tick"] = tick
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

            waiting_req = self._find_request_ref(next_waiting["request_id"])
            prev_waiting_req_state: Optional[dict[str, Any]] = None
            if waiting_req is not None:
                prev_waiting_req_state = {
                    "status": waiting_req["status"],
                    "allocated_tick": waiting_req["allocated_tick"],
                    "wait_ticks": waiting_req["wait_ticks"],
                    "updated_at": waiting_req["updated_at"],
                }
                waiting_req["status"] = STATUS_ALLOCATED
                waiting_req["allocated_tick"] = tick
                waiting_req["wait_ticks"] = wait_ticks
                waiting_req["updated_at"] = now

            new_allocation = {
                "allocation_id": new_alloc_id,
                "request_id": next_waiting["request_id"],
                "student_id": next_waiting["student_id"],
                "book_id": clean_book_id,
                "allocated_tick": tick,
                "allocated_at": now,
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
            book["available_copies"] += 1
            book["request_count"] = max(0, book["request_count"] - 1)
            req = self._find_request_ref(tx["request_id"])
            if req is not None:
                req["status"] = STATUS_CANCELLED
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
                    waiting_req["updated_at"] = _utc_now()

            # Restore original borrower's active allocation & request status
            self.active_allocations.append(dict(returned_alloc))
            returned_req = self._find_request_ref(returned_alloc["request_id"])
            prev_ret_state = tx.get("prev_returned_req_state")
            if returned_req is not None and prev_ret_state is not None:
                returned_req["status"] = prev_ret_state["status"]
                returned_req["returned_tick"] = prev_ret_state["returned_tick"]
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
