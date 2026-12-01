"""
Manual FIFO Queue implementation using linked nodes.

Usage in LIBRARY FLOW:
- Manages waiting lists for books under the FIFO (First In, First Out) policy.
- Ensures O(1) enqueue and O(1) dequeue operations without using collections.deque
  or Python list.pop(0).
- Supports duplicate request checking, queue position inspection, and removal on
  transaction undo.
"""

from __future__ import annotations

from typing import Any, Callable, Iterator, Optional


class QueueNode:
    """Single node in the linked FIFO Queue."""

    def __init__(self, data: Any, next_node: Optional[QueueNode] = None) -> None:
        self.data = data
        self.next: Optional[QueueNode] = next_node


class Queue:
    """
    Manually implemented FIFO Queue backed by singly linked QueueNode objects.

    Time Complexities:
    - enqueue / dequeue / peek / is_empty / size: O(1)
    - contains / position_of / remove_matching / to_list: O(n)
    """

    def __init__(self) -> None:
        self.front: Optional[QueueNode] = None
        self.rear: Optional[QueueNode] = None
        self._size: int = 0

    def is_empty(self) -> bool:
        """Return True if the queue has no elements."""
        return self._size == 0

    def size(self) -> int:
        """Return the number of items in the queue."""
        return self._size

    def __len__(self) -> int:
        return self._size

    def enqueue(self, item: Any) -> None:
        """Add an item to the back (rear) of the queue in O(1) time."""
        new_node = QueueNode(item)
        if self.rear is None:
            self.front = new_node
            self.rear = new_node
        else:
            self.rear.next = new_node
            self.rear = new_node
        self._size += 1

    def enqueue_front(self, item: Any) -> None:
        """
        Insert an item at the front of the queue in O(1) time.
        Used exclusively when rolling back a dequeue during transaction undo
        so the original FIFO waiting position is preserved.
        """
        new_node = QueueNode(item, self.front)
        self.front = new_node
        if self.rear is None:
            self.rear = new_node
        self._size += 1

    def dequeue(self) -> Any:
        """Remove and return the item at the front of the queue in O(1) time."""
        if self.front is None:
            raise IndexError("Cannot dequeue from an empty queue.")
        removed_data = self.front.data
        self.front = self.front.next
        if self.front is None:
            self.rear = None
        self._size -= 1
        return removed_data

    def peek(self) -> Any:
        """Return the front item without removing it."""
        if self.front is None:
            raise IndexError("Cannot peek an empty queue.")
        return self.front.data

    def contains(self, predicate: Callable[[Any], bool]) -> bool:
        """Return True if any queued item satisfies predicate."""
        current = self.front
        while current is not None:
            if predicate(current.data):
                return True
            current = current.next
        return False

    def position_of(self, predicate: Callable[[Any], bool]) -> int:
        """
        Return the 1-based FIFO position of the first matching item, or -1 if absent.
        """
        position = 1
        current = self.front
        while current is not None:
            if predicate(current.data):
                return position
            current = current.next
            position += 1
        return -1

    def remove_matching(self, predicate: Callable[[Any], bool]) -> Optional[Any]:
        """
        Remove and return the first item satisfying predicate while preserving
        FIFO order for all remaining items. Returns None if not found.
        """
        prev: Optional[QueueNode] = None
        current = self.front

        while current is not None:
            if predicate(current.data):
                removed_data = current.data
                if prev is None:
                    self.front = current.next
                    if self.front is None:
                        self.rear = None
                else:
                    prev.next = current.next
                    if current.next is None:
                        self.rear = prev
                self._size -= 1
                return removed_data

            prev = current
            current = current.next

        return None

    def clear(self) -> None:
        """Remove all items from the queue."""
        self.front = None
        self.rear = None
        self._size = 0

    def to_list(self) -> list[Any]:
        """Return a snapshot list of queued items from front to rear."""
        items: list[Any] = []
        current = self.front
        while current is not None:
            items.append(current.data)
            current = current.next
        return items

    def __iter__(self) -> Iterator[Any]:
        current = self.front
        while current is not None:
            yield current.data
            current = current.next
