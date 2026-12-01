"""
Manual Priority Queue (Binary Min-Heap) implementation.

Usage in LIBRARY FLOW:
- Powers Priority-Based Allocation: students with higher priority (smaller
  priority score, e.g., Priority 1 before Priority 2) are allocated returned
  books first, with FIFO tie-breaking via a monotonic sequence counter.
- Powers Fairness-Aware Allocation: supports dynamic priority recalculation
  (aging) via `rebalance(priority_fn)` and Floyd's O(n) bottom-up heapify so
  long-waiting students steadily gain priority and are never starved.
- Implemented manually over a dynamically resized contiguous slot buffer without
  using Python's `heapq` module.
"""

from __future__ import annotations

from typing import Any, Callable, Optional


class _HeapEntry:
    """Internal heap node holding priority key, arrival sequence, and payload."""

    __slots__ = ("priority", "seq", "item")

    def __init__(self, priority: float, seq: int, item: Any) -> None:
        self.priority = priority
        self.seq = seq
        self.item = item

    def __lt__(self, other: _HeapEntry) -> bool:
        if self.priority != other.priority:
            return self.priority < other.priority
        # Tie-breaker: earlier arrival (smaller sequence number) comes first
        return self.seq < other.seq


class PriorityQueue:
    """
    Manual Binary Min-Heap Priority Queue.

    Lower numeric priority values have higher urgency and are dequeued first.
    Equal priorities break ties strictly in FIFO arrival order.

    Time Complexities:
    - push / pop: O(log n)
    - peek / size / is_empty: O(1)
    - rebalance (bottom-up heapify): O(n)
    - to_sorted_list: O(n log n) non-destructive snapshot
    """

    DEFAULT_CAPACITY = 16

    def __init__(self, initial_capacity: int = DEFAULT_CAPACITY) -> None:
        if initial_capacity < 1:
            initial_capacity = self.DEFAULT_CAPACITY
        self._capacity: int = initial_capacity
        self._heap: list[Optional[_HeapEntry]] = [None] * self._capacity
        self._size: int = 0
        self._seq_counter: int = 0

    def is_empty(self) -> bool:
        """Return True if the priority queue is empty."""
        return self._size == 0

    def size(self) -> int:
        """Return the number of items in the priority queue."""
        return self._size

    def __len__(self) -> int:
        return self._size

    def _resize(self, new_capacity: int) -> None:
        """Manually allocate a larger backing buffer and copy heap elements."""
        new_heap: list[Optional[_HeapEntry]] = [None] * new_capacity
        for i in range(self._size):
            new_heap[i] = self._heap[i]
        self._heap = new_heap
        self._capacity = new_capacity

    def _swap(self, i: int, j: int) -> None:
        self._heap[i], self._heap[j] = self._heap[j], self._heap[i]

    def _sift_up(self, index: int) -> None:
        """Restore min-heap invariant upward from index in O(log n) time."""
        while index > 0:
            parent = (index - 1) // 2
            child_entry = self._heap[index]
            parent_entry = self._heap[parent]
            assert child_entry is not None and parent_entry is not None
            if child_entry < parent_entry:
                self._swap(index, parent)
                index = parent
            else:
                break

    def _sift_down(self, index: int) -> None:
        """Restore min-heap invariant downward from index in O(log n) time."""
        while True:
            left = 2 * index + 1
            right = 2 * index + 2
            smallest = index

            if left < self._size:
                left_entry = self._heap[left]
                smallest_entry = self._heap[smallest]
                assert left_entry is not None and smallest_entry is not None
                if left_entry < smallest_entry:
                    smallest = left

            if right < self._size:
                right_entry = self._heap[right]
                smallest_entry = self._heap[smallest]
                assert right_entry is not None and smallest_entry is not None
                if right_entry < smallest_entry:
                    smallest = right

            if smallest != index:
                self._swap(index, smallest)
                index = smallest
            else:
                break

    def _heapify(self) -> None:
        """Restore heap invariant in O(n) time using bottom-up Floyd's algorithm."""
        for i in range((self._size // 2) - 1, -1, -1):
            self._sift_down(i)

    def push(self, item: Any, priority: float, seq: Optional[int] = None) -> None:
        """
        Insert an item with the given numeric priority (smaller = higher urgency).
        Optional `seq` allows restoring an entry's original tie-break sequence on undo.
        """
        if self._size == self._capacity:
            self._resize(self._capacity * 2)

        entry_seq = self._seq_counter if seq is None else seq
        if seq is None or seq >= self._seq_counter:
            self._seq_counter = entry_seq + 1
        entry = _HeapEntry(priority=priority, seq=entry_seq, item=item)
        self._heap[self._size] = entry
        self._size += 1
        self._sift_up(self._size - 1)

    def pop(self) -> Any:
        """Remove and return the highest-priority item."""
        _, item = self.pop_with_priority()
        return item

    def pop_with_priority(self) -> tuple[float, Any]:
        """Remove and return (priority, item) for the highest-priority entry."""
        if self._size == 0:
            raise IndexError("Cannot pop from an empty priority queue.")

        root = self._heap[0]
        assert root is not None
        last_index = self._size - 1
        self._heap[0] = self._heap[last_index]
        self._heap[last_index] = None
        self._size -= 1

        if self._size > 0:
            self._sift_down(0)

        return root.priority, root.item

    def peek(self) -> Any:
        """Return the highest-priority item without removing it."""
        if self._size == 0:
            raise IndexError("Cannot peek an empty priority queue.")
        root = self._heap[0]
        assert root is not None
        return root.item

    def peek_with_priority(self) -> tuple[float, Any]:
        """Return (priority, item) for the top entry without removing it."""
        if self._size == 0:
            raise IndexError("Cannot peek an empty priority queue.")
        root = self._heap[0]
        assert root is not None
        return root.priority, root.item

    def contains(self, predicate: Callable[[Any], bool]) -> bool:
        """Return True if any queued item matches predicate."""
        for i in range(self._size):
            entry = self._heap[i]
            if entry is not None and predicate(entry.item):
                return True
        return False

    def remove_matching(self, predicate: Callable[[Any], bool]) -> Optional[Any]:
        """
        Remove and return the first entry whose item satisfies predicate,
        restoring the heap invariant in O(log n) time after linear scan.
        """
        for i in range(self._size):
            entry = self._heap[i]
            if entry is not None and predicate(entry.item):
                removed_item = entry.item
                last_index = self._size - 1
                if i == last_index:
                    self._heap[last_index] = None
                    self._size -= 1
                else:
                    self._heap[i] = self._heap[last_index]
                    self._heap[last_index] = None
                    self._size -= 1
                    # Replaced element could need to move either up or down
                    self._sift_up(i)
                    self._sift_down(i)
                return removed_item
        return None

    def rebalance(self, priority_fn: Callable[[Any], float]) -> None:
        """
        Recompute priority scores for all queued items (used for fairness-aware
        waiting-time aging) and restore heap order in O(n) time.
        """
        for i in range(self._size):
            entry = self._heap[i]
            if entry is not None:
                entry.priority = priority_fn(entry.item)
        self._heapify()

    def clear(self) -> None:
        """Reset the priority queue to empty."""
        self._heap = [None] * self._capacity
        self._size = 0
        self._seq_counter = 0

    def to_list(self) -> list[Any]:
        """Return queued items in current heap storage order."""
        items: list[Any] = []
        for i in range(self._size):
            entry = self._heap[i]
            if entry is not None:
                items.append(entry.item)
        return items

    def to_sorted_list(self) -> list[Any]:
        """
        Return a non-destructive snapshot of items in exact dequeue order
        (highest priority first, ties broken by FIFO sequence).
        """
        clone = PriorityQueue(initial_capacity=max(self._size, self.DEFAULT_CAPACITY))
        for i in range(self._size):
            entry = self._heap[i]
            if entry is not None:
                clone._heap[i] = _HeapEntry(entry.priority, entry.seq, entry.item)
        clone._size = self._size
        clone._seq_counter = self._seq_counter
        # Already a valid heap; pop repeatedly for exact dequeue order
        ordered: list[Any] = []
        while not clone.is_empty():
            ordered.append(clone.pop())
        return ordered
