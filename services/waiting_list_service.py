"""
Per-Book Waiting List Service.

Uses manually implemented DSA modules:
- HashTable: Maps `book_id -> Queue | PriorityQueue`.
- Queue: FIFO waiting list for POLICY_FIFO.
- PriorityQueue: Binary Min-Heap for POLICY_PRIORITY and POLICY_FAIRNESS.
- Merge Sort: Deterministic ordering when migrating or serializing entries.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from dsa import HashTable, PriorityQueue, Queue, merge_sort
from services.constants import (
    FAIRNESS_AGING_RATE,
    POLICY_FAIRNESS,
    POLICY_FIFO,
    POLICY_PRIORITY,
    VALID_POLICIES,
    ValidationError,
)


def compute_fairness_score(entry: dict[str, Any], current_tick: int) -> float:
    """
    Transparent waiting-time-based priority formula for Fairness-Aware Allocation:
        effective_priority = base_priority - (FAIRNESS_AGING_RATE * wait_ticks)

    Because PriorityQueue is a min-heap (smaller score = higher urgency),
    longer waiting times steadily reduce effective_priority so lower-priority
    students are guaranteed to eventually overtake newly arrived high-priority ones.
    """
    wait_ticks = max(0, current_tick - entry["enqueue_tick"])
    return round(entry["base_priority"] - (FAIRNESS_AGING_RATE * wait_ticks), 4)


class WaitingListService:
    """Manages per-book waiting queues according to the active allocation strategy."""

    def __init__(self, policy: str = POLICY_FIFO) -> None:
        if policy not in VALID_POLICIES:
            raise ValidationError(f"Unsupported allocation policy: {policy}")
        self.policy: str = policy
        self._queues = HashTable()  # book_id -> Queue | PriorityQueue
        self._seq_counter: int = 0

    def clear(self) -> None:
        self._queues.clear()
        self._seq_counter = 0

    def _entry_score(self, entry: dict[str, Any], current_tick: int) -> float:
        if self.policy == POLICY_FAIRNESS:
            return compute_fairness_score(entry, current_tick)
        return float(entry["base_priority"])

    def _create_container(self) -> Queue | PriorityQueue:
        return Queue() if self.policy == POLICY_FIFO else PriorityQueue()

    def _get_or_create_container(self, book_id: str) -> Queue | PriorityQueue:
        container = self._queues.get(book_id)
        if container is None:
            container = self._create_container()
            self._queues.put(book_id, container)
        return container

    def set_policy(self, new_policy: str, current_tick: int) -> None:
        """
        Switch allocation strategy and rebuild all active book waiting containers
        using the target DSA structure (Queue for FIFO, PriorityQueue for Priority/Fairness).
        """
        if new_policy not in VALID_POLICIES:
            raise ValidationError(f"Unsupported allocation policy: {new_policy}")
        if new_policy == self.policy:
            return

        snapshot = self.export_all(current_tick=current_tick)
        self.policy = new_policy
        self._queues.clear()

        for book_id, entries in snapshot.items():
            # Restore chronological arrival order first via manual Merge Sort
            ordered_by_arrival = merge_sort(entries, key=lambda e: e["seq"])
            container = self._create_container()
            for entry in ordered_by_arrival:
                if isinstance(container, Queue):
                    container.enqueue(entry)
                else:
                    container.push(
                        entry,
                        priority=self._entry_score(entry, current_tick),
                        seq=entry["seq"],
                    )
            if len(container) > 0:
                self._queues.put(book_id, container)

    def load_all(
        self,
        waiting_lists: dict[str, list[dict[str, Any]]],
        policy: str,
        current_tick: int,
    ) -> None:
        """Restore per-book waiting lists from JSON persistence."""
        if policy not in VALID_POLICIES:
            policy = POLICY_FIFO
        self.policy = policy
        self._queues.clear()
        max_seq = 0

        for book_id, entries in waiting_lists.items():
            if not entries:
                continue
            container = self._create_container()
            for raw in entries:
                entry = dict(raw)
                seq = int(entry.get("seq", max_seq + 1))
                entry["seq"] = seq
                if seq > max_seq:
                    max_seq = seq
                if isinstance(container, Queue):
                    container.enqueue(entry)
                else:
                    container.push(
                        entry,
                        priority=self._entry_score(entry, current_tick),
                        seq=seq,
                    )
            self._queues.put(book_id, container)

        self._seq_counter = max_seq + 1

    def export_all(self, current_tick: int) -> dict[str, list[dict[str, Any]]]:
        """Export per-book waiting lists as serializable lists."""
        exported: dict[str, list[dict[str, Any]]] = {}
        for book_id, container in self._queues.items():
            if len(container) == 0:
                continue
            if isinstance(container, Queue):
                exported[book_id] = [dict(e) for e in container.to_list()]
            else:
                if self.policy == POLICY_FAIRNESS:
                    container.rebalance(lambda e: compute_fairness_score(e, current_tick))
                exported[book_id] = [dict(e) for e in container.to_sorted_list()]
        return exported

    def is_waiting(self, book_id: str, student_id: str) -> bool:
        """Check whether `student_id` is already queued for `book_id`."""
        container = self._queues.get(book_id)
        if container is None:
            return False
        return container.contains(lambda e: e["student_id"] == student_id)

    def enqueue(
        self,
        book_id: str,
        entry: dict[str, Any],
        current_tick: int,
    ) -> dict[str, Any]:
        """Add a waiting entry to the book's Queue or PriorityQueue."""
        container = self._get_or_create_container(book_id)
        record = dict(entry)
        if "seq" not in record:
            self._seq_counter += 1
            record["seq"] = self._seq_counter
        elif record["seq"] >= self._seq_counter:
            self._seq_counter = record["seq"] + 1

        if isinstance(container, Queue):
            container.enqueue(record)
        else:
            container.push(
                record,
                priority=self._entry_score(record, current_tick),
                seq=record["seq"],
            )
        return dict(record)

    def get_waiting_list(
        self,
        book_id: str,
        current_tick: int,
    ) -> list[dict[str, Any]]:
        """
        Return the ordered waiting list for `book_id` with 1-based positions,
        waiting time in ticks, and effective priority scores.
        """
        container = self._queues.get(book_id)
        if container is None or len(container) == 0:
            return []

        if isinstance(container, Queue):
            ordered = container.to_list()
        else:
            if self.policy == POLICY_FAIRNESS:
                container.rebalance(lambda e: compute_fairness_score(e, current_tick))
            ordered = container.to_sorted_list()

        enriched: list[dict[str, Any]] = []
        for idx, item in enumerate(ordered, start=1):
            wait_ticks = max(0, current_tick - item["enqueue_tick"])
            enriched.append(
                {
                    **item,
                    "position": idx,
                    "wait_ticks": wait_ticks,
                    "effective_priority": self._entry_score(item, current_tick),
                }
            )
        return enriched

    def get_waiting_position(
        self,
        book_id: str,
        student_id: str,
        current_tick: int,
    ) -> int:
        """
        Return the 1-based waiting position for `student_id` on `book_id`, or -1 if absent.
        Uses Queue.position_of directly under FIFO.
        """
        container = self._queues.get(book_id)
        if container is None or len(container) == 0:
            return -1

        if isinstance(container, Queue):
            return container.position_of(lambda e: e["student_id"] == student_id)

        ordered = self.get_waiting_list(book_id, current_tick)
        for item in ordered:
            if item["student_id"] == student_id:
                return item["position"]
        return -1

    def pop_next_eligible(
        self,
        book_id: str,
        is_eligible_fn: Callable[[dict[str, Any]], bool],
        current_tick: int,
    ) -> Optional[dict[str, Any]]:
        """
        Pop and return the next eligible waiting entry for `book_id` according
        to the active strategy. Ineligible entries (e.g., students temporarily at
        their borrowing limit) are skipped and preserved in the waiting list.
        """
        container = self._queues.get(book_id)
        if container is None or len(container) == 0:
            return None

        if isinstance(container, PriorityQueue) and self.policy == POLICY_FAIRNESS:
            container.rebalance(lambda e: compute_fairness_score(e, current_tick))

        skipped: list[dict[str, Any]] = []
        selected: Optional[dict[str, Any]] = None

        while not container.is_empty():
            candidate = container.dequeue() if isinstance(container, Queue) else container.pop()
            if is_eligible_fn(candidate):
                selected = candidate
                break
            skipped.append(candidate)

        # Restore skipped ineligible entries in their original order/priority
        if skipped:
            if isinstance(container, Queue):
                for item in reversed(skipped):
                    container.enqueue_front(item)
            else:
                for item in skipped:
                    container.push(
                        item,
                        priority=self._entry_score(item, current_tick),
                        seq=item["seq"],
                    )

        return dict(selected) if selected is not None else None

    def remove_student(self, book_id: str, student_id: str) -> Optional[dict[str, Any]]:
        """Remove a specific student from `book_id`'s waiting list."""
        container = self._queues.get(book_id)
        if container is None:
            return None
        removed = container.remove_matching(lambda e: e["student_id"] == student_id)
        return dict(removed) if removed is not None else None

    def restore_front_for_undo(
        self,
        book_id: str,
        entry: dict[str, Any],
        current_tick: int,
    ) -> None:
        """
        Restore a dequeued waiting entry back into its original place during undo.
        """
        container = self._get_or_create_container(book_id)
        record = dict(entry)
        if isinstance(container, Queue):
            container.enqueue_front(record)
        else:
            container.push(
                record,
                priority=self._entry_score(record, current_tick),
                seq=record.get("seq"),
            )

    def remove_book_queue(self, book_id: str) -> None:
        """Delete the waiting container for a book (e.g., when a book is deleted)."""
        self._queues.delete(book_id)
