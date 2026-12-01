"""
Manual Singly Linked List implementation for Book Inventory management.

Usage in LIBRARY FLOW:
- Stores the master collection of book records dynamically using linked BookNode
  objects rather than relying on Python's built-in list as the primary container.
- Supports sequential traversal for inventory listing, editing, deletion, and
  exporting snapshots to JSON or UI views.
"""

from __future__ import annotations

from typing import Any, Callable, Iterator, Optional


class BookNode:
    """Single node in the Singly Linked List holding a book record."""

    def __init__(self, data: Any, next_node: Optional[BookNode] = None) -> None:
        self.data = data
        self.next: Optional[BookNode] = next_node


class SinglyLinkedList:
    """
    Manually implemented Singly Linked List with head and tail pointers.

    Time Complexities:
    - append / prepend: O(1)
    - find / update / delete: O(n)
    - to_list / traversal: O(n)
    - size / is_empty: O(1)
    """

    def __init__(self) -> None:
        self.head: Optional[BookNode] = None
        self.tail: Optional[BookNode] = None
        self._size: int = 0

    def is_empty(self) -> bool:
        """Return True if the linked list contains no nodes."""
        return self._size == 0

    def size(self) -> int:
        """Return the number of nodes in the linked list in O(1) time."""
        return self._size

    def __len__(self) -> int:
        return self._size

    def append(self, data: Any) -> None:
        """Insert a new node at the end of the linked list in O(1) time."""
        new_node = BookNode(data)
        if self.head is None:
            self.head = new_node
            self.tail = new_node
        else:
            assert self.tail is not None
            self.tail.next = new_node
            self.tail = new_node
        self._size += 1

    def prepend(self, data: Any) -> None:
        """Insert a new node at the beginning of the linked list in O(1) time."""
        new_node = BookNode(data, self.head)
        self.head = new_node
        if self.tail is None:
            self.tail = new_node
        self._size += 1

    def find(self, predicate: Callable[[Any], bool]) -> Optional[Any]:
        """Traverse nodes from head and return the first item matching predicate."""
        current = self.head
        while current is not None:
            if predicate(current.data):
                return current.data
            current = current.next
        return None

    def find_by_key(self, key: str, value: Any) -> Optional[Any]:
        """Convenience lookup for dict-like or object records matching key == value."""
        current = self.head
        while current is not None:
            record = current.data
            if isinstance(record, dict) and record.get(key) == value:
                return record
            if hasattr(record, key) and getattr(record, key) == value:
                return record
            current = current.next
        return None

    def update(
        self,
        predicate: Callable[[Any], bool],
        updater: Callable[[Any], Any],
    ) -> bool:
        """
        Find the first node matching predicate and replace its data with updater(data).
        Returns True if a matching node was found and updated, else False.
        """
        current = self.head
        while current is not None:
            if predicate(current.data):
                current.data = updater(current.data)
                return True
            current = current.next
        return False

    def delete(self, predicate: Callable[[Any], bool]) -> Optional[Any]:
        """
        Remove the first node matching predicate and return its stored data.
        Returns None if no matching node exists.
        """
        prev: Optional[BookNode] = None
        current = self.head

        while current is not None:
            if predicate(current.data):
                removed_data = current.data
                if prev is None:
                    # Deleting head node
                    self.head = current.next
                    if self.head is None:
                        self.tail = None
                else:
                    prev.next = current.next
                    if current.next is None:
                        # Deleted the tail node
                        self.tail = prev
                self._size -= 1
                return removed_data

            prev = current
            current = current.next

        return None

    def clear(self) -> None:
        """Remove all nodes from the linked list."""
        self.head = None
        self.tail = None
        self._size = 0

    def to_list(self) -> list[Any]:
        """Convert linked list contents to a Python list for serialization/UI output."""
        result: list[Any] = []
        current = self.head
        while current is not None:
            result.append(current.data)
            current = current.next
        return result

    def __iter__(self) -> Iterator[Any]:
        current = self.head
        while current is not None:
            yield current.data
            current = current.next
