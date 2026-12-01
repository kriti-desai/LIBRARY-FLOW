"""
Analytics Service for LIBRARY FLOW.

Computes real-time library metrics strictly from live `LibraryService` data
using the manually implemented `HashTable` and `merge_sort` modules.
Never fabricates or hardcodes analytics values.
"""

from __future__ import annotations

from typing import Any

from dsa import HashTable, merge_sort
from services.constants import (
    STATUS_ALLOCATED,
    STATUS_CANCELLED,
    STATUS_RETURNED,
    STATUS_WAITING,
)
from services.library_service import LibraryService


class AnalyticsService:
    """Computes live inventory, demand, waiting, and allocation analytics."""

    def __init__(self, library_service: LibraryService) -> None:
        self.library = library_service

    def get_dashboard_analytics(
        self,
        top_n: int = 5,
        recent_tx_limit: int = 8,
    ) -> dict[str, Any]:
        """Compute full dashboard metrics and chart datasets from real library state."""
        with self.library.state_lock:
            return self._compute_dashboard_analytics(
                top_n=top_n,
                recent_tx_limit=recent_tx_limit,
            )

    def _compute_dashboard_analytics(
        self,
        top_n: int = 5,
        recent_tx_limit: int = 8,
    ) -> dict[str, Any]:
        books = self.library.books.inventory.to_list()
        students = self.library.list_students()
        requests = self.library.requests
        active_allocations = self.library.active_allocations
        waiting_lists = self.library.get_all_waiting_lists()
        current_tick = int(self.library.meta.get("tick_counter", 0))

        total_books = len(books)
        total_copies = 0
        available_copies = 0
        for book in books:
            total_copies += int(book["total_copies"])
            available_copies += int(book["available_copies"])
        issued_copies = max(0, total_copies - available_copies)

        # Count waiting entries & compute current waiting times
        waiting_entries_count = 0
        waiting_student_ids = HashTable()
        waiting_times: list[int] = []

        for _, entries in waiting_lists.items():
            for entry in entries:
                waiting_entries_count += 1
                waiting_student_ids.put(entry["student_id"], True)
                waiting_times.append(max(0, current_tick - int(entry["enqueue_tick"])))

        # Request status breakdown & served wait times
        allocated_reqs = 0
        waiting_reqs = 0
        returned_reqs = 0
        cancelled_reqs = 0
        policy_counts = HashTable()
        category_alloc_counts = HashTable()

        for req in requests:
            status = req["status"]
            if status == STATUS_ALLOCATED:
                allocated_reqs += 1
            elif status == STATUS_WAITING:
                waiting_reqs += 1
            elif status == STATUS_RETURNED:
                returned_reqs += 1
            elif status == STATUS_CANCELLED:
                cancelled_reqs += 1

            if status in (STATUS_ALLOCATED, STATUS_RETURNED) and req.get("wait_ticks") is not None:
                waiting_times.append(int(req["wait_ticks"]))

        # Active + historical allocations by book category & policy via HashTable
        for alloc in active_allocations:
            policy = alloc.get("policy_used", self.library.get_policy())
            policy_counts.put(policy, policy_counts.get(policy, 0) + 1)
            book = self.library.books.book_index.get(alloc["book_id"])
            category = book["category"] if book is not None else "Unknown"
            category_alloc_counts.put(
                category, category_alloc_counts.get(category, 0) + 1
            )

        # Also compute demand by category across all books via HashTable
        category_demand = HashTable()
        for book in books:
            cat = book["category"]
            category_demand.put(cat, category_demand.get(cat, 0) + int(book["request_count"]))

        # Sort books by demand descending via manual Merge Sort
        sorted_by_demand = merge_sort(
            [dict(b) for b in books],
            key=lambda b: (int(b["request_count"]), int(b["total_copies"]) - int(b["available_copies"])),
            reverse=True,
        )
        most_requested_books = sorted_by_demand[:top_n]

        # High-demand books: requested at least once AND (exhausted OR requests >= total_copies)
        high_demand_books = [
            b
            for b in sorted_by_demand
            if int(b["request_count"]) > 0
            and (int(b["available_copies"]) == 0 or int(b["request_count"]) >= int(b["total_copies"]))
        ]

        avg_waiting_ticks = (
            round(sum(waiting_times) / len(waiting_times), 2) if waiting_times else 0.0
        )

        # Allocation distribution per book (top books by issued + demand)
        book_distribution = [
            {
                "book_id": b["book_id"],
                "title": b["title"],
                "total_copies": int(b["total_copies"]),
                "available_copies": int(b["available_copies"]),
                "issued_copies": int(b["total_copies"]) - int(b["available_copies"]),
                "request_count": int(b["request_count"]),
                "waiting_count": len(waiting_lists.get(b["book_id"], [])),
            }
            for b in sorted_by_demand
        ]

        total_non_cancelled_requests = allocated_reqs + waiting_reqs + returned_reqs
        requests_served = allocated_reqs + returned_reqs

        recent_transactions = self.library.get_transactions(newest_first=True)[:recent_tx_limit]

        return {
            "summary": {
                "total_books": total_books,
                "total_copies": total_copies,
                "available_copies": available_copies,
                "issued_copies": issued_copies,
                "registered_students": len(students),
                "waiting_students": len(waiting_student_ids),
                "waiting_entries": waiting_entries_count,
                "total_requests": total_non_cancelled_requests,
                "requests_served": requests_served,
                "active_requests_waiting": waiting_reqs,
                "cancelled_requests": cancelled_reqs,
                "average_waiting_ticks": avg_waiting_ticks,
                "active_policy": self.library.get_policy(),
                "current_tick": current_tick,
                "undo_stack_size": len(self.library.get_undo_stack_items()),
            },
            "most_requested_books": most_requested_books,
            "high_demand_books": high_demand_books,
            "allocation_distribution": {
                "by_status": {
                    "allocated": allocated_reqs,
                    "waiting": waiting_reqs,
                    "returned": returned_reqs,
                },
                "by_policy": dict(policy_counts.items()),
                "by_category_active": dict(category_alloc_counts.items()),
                "demand_by_category": dict(category_demand.items()),
                "by_book": book_distribution,
            },
            "recent_transactions": recent_transactions,
        }
