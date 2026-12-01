"""
Manual LIFO Stack implementation using linked nodes.

Usage in LIBRARY FLOW:
- Stores reversible issue/return/request transaction records in LIFO order.
- Powers the Transaction History Undo feature so the most recent supported
  transaction can be safely rolled back in O(1) time.
"""

from __future__ import annotations

from typing import Any, Iterator, Optional


class StackNode:
    """Single node in the linked LIFO Stack."""

    def __init__(self, data: Any, next_node: Optional[StackNode] = None) -> None:
        self.data = data
        self.next: Optional[StackNode] = next_node


class Stack:
    """
    Manually implemented LIFO Stack backed by linked StackNode objects.

    Time Complexities:
    - push / pop / peek / is_empty / size: O(1)
    - to_list: O(n)
    """

    def __init__(self) -> None:
        self.top: Optional[StackNode] = None
        self._size: int = 0

    def is_empty(self) -> bool:
        """Return True if the stack has no elements."""
        return self._size == 0

    def size(self) -> int:
        """Return the number of items on the stack."""
        return self._size

    def __len__(self) -> int:
        return self._size

    def push(self, item: Any) -> None:
        """Push an item onto the top of the stack in O(1) time."""
        self.top = StackNode(item, self.top)
        self._size += 1

    def pop(self) -> Any:
        """Remove and return the top item from the stack in O(1) time."""
        if self.top is None:
            raise IndexError("Cannot pop from an empty stack.")
        removed_data = self.top.data
        self.top = self.top.next
        self._size -= 1
        return removed_data

    def peek(self) -> Any:
        """Return the top item without removing it."""
        if self.top is None:
            raise IndexError("Cannot peek an empty stack.")
        return self.top.data

    def clear(self) -> None:
        """Remove all items from the stack."""
        self.top = None
        self._size = 0

    def to_list(self) -> list[Any]:
        """Return a snapshot list ordered from top (most recent) to bottom."""
        items: list[Any] = []
        current = self.top
        while current is not None:
            items.append(current.data)
            current = current.next
        return items

    def __iter__(self) -> Iterator[Any]:
        current = self.top
        while current is not None:
            yield current.data
            current = current.next
