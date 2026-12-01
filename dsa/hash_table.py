"""
Manual Hash Table implementation with Separate Chaining and dynamic rehashing.

Usage in LIBRARY FLOW:
- Provides O(1) average-time lookup of book records by `book_id` without
  relying on Python's built-in `dict` as the lookup structure.
- Uses a polynomial rolling hash function over stringified keys and linked
  HashNode chains to resolve hash collisions cleanly.
"""

from __future__ import annotations

from typing import Any, Optional


class HashNode:
    """Linked-list node stored inside a HashTable bucket for collision chaining."""

    def __init__(
        self,
        key: Any,
        value: Any,
        next_node: Optional[HashNode] = None,
    ) -> None:
        self.key = key
        self.value = value
        self.next: Optional[HashNode] = next_node


class HashTable:
    """
    Manually implemented Hash Table using Separate Chaining.

    Time Complexities:
    - put / get / delete / contains: O(1) average, O(n) worst-case
    -Automatic rehashing triggers when load factor exceeds 0.75.
    """

    DEFAULT_CAPACITY = 17
    MAX_LOAD_FACTOR = 0.75

    def __init__(self, initial_capacity: int = DEFAULT_CAPACITY) -> None:
        if initial_capacity < 3:
            initial_capacity = self.DEFAULT_CAPACITY
        self._capacity: int = initial_capacity
        self._buckets: list[Optional[HashNode]] = [None] * self._capacity
        self._size: int = 0

    def _hash(self, key: Any, capacity: Optional[int] = None) -> int:
        """
        Compute a deterministic bucket index using a polynomial rolling hash
        with prime base 31.
        """
        cap = capacity if capacity is not None else self._capacity
        key_str = str(key)
        hash_value = 0
        for ch in key_str:
            hash_value = (hash_value * 31 + ord(ch)) % cap
        return hash_value

    def _next_prime(self, n: int) -> int:
        """Find the smallest prime >= n for better bucket distribution on rehash."""
        candidate = n if n % 2 != 0 else n + 1
        while True:
            is_prime = True
            divisor = 3
            while divisor * divisor <= candidate:
                if candidate % divisor == 0:
                    is_prime = False
                    break
                divisor += 2
            if is_prime:
                return candidate
            candidate += 2

    def _rehash(self) -> None:
        """Expand bucket array and redistribute all existing HashNodes."""
        new_capacity = self._next_prime(self._capacity * 2)
        new_buckets: list[Optional[HashNode]] = [None] * new_capacity

        for head in self._buckets:
            current = head
            while current is not None:
                next_node = current.next
                index = self._hash(current.key, new_capacity)
                # Prepend node into new bucket chain
                current.next = new_buckets[index]
                new_buckets[index] = current
                current = next_node

        self._buckets = new_buckets
        self._capacity = new_capacity

    def load_factor(self) -> float:
        """Return current load factor (entries / bucket capacity)."""
        return self._size / self._capacity

    def bucket_count(self) -> int:
        """Return current number of buckets."""
        return self._capacity

    def size(self) -> int:
        """Return number of key-value entries stored."""
        return self._size

    def __len__(self) -> int:
        return self._size

    def is_empty(self) -> bool:
        """Return True if the hash table contains zero entries."""
        return self._size == 0

    def put(self, key: Any, value: Any) -> None:
        """Insert a key-value pair or update the value if the key already exists."""
        if (self._size + 1) / self._capacity > self.MAX_LOAD_FACTOR:
            self._rehash()

        index = self._hash(key)
        current = self._buckets[index]
        while current is not None:
            if current.key == key:
                current.value = value
                return
            current = current.next

        # Insert new HashNode at the head of the bucket's chain
        self._buckets[index] = HashNode(key, value, self._buckets[index])
        self._size += 1

    def get(self, key: Any, default: Any = None) -> Any:
        """Return the value mapped to key, or default if key is not present."""
        index = self._hash(key)
        current = self._buckets[index]
        while current is not None:
            if current.key == key:
                return current.value
            current = current.next
        return default

    def contains(self, key: Any) -> bool:
        """Return True if key exists in the hash table."""
        index = self._hash(key)
        current = self._buckets[index]
        while current is not None:
            if current.key == key:
                return True
            current = current.next
        return False

    def __contains__(self, key: Any) -> bool:
        return self.contains(key)

    def delete(self, key: Any) -> bool:
        """
        Remove the entry for key. Returns True if removed, False if not found.
        """
        index = self._hash(key)
        prev: Optional[HashNode] = None
        current = self._buckets[index]

        while current is not None:
            if current.key == key:
                if prev is None:
                    self._buckets[index] = current.next
                else:
                    prev.next = current.next
                self._size -= 1
                return True
            prev = current
            current = current.next

        return False

    def clear(self) -> None:
        """Reset all buckets and size."""
        self._buckets = [None] * self._capacity
        self._size = 0

    def keys(self) -> list[Any]:
        """Return a list of all stored keys."""
        result: list[Any] = []
        for head in self._buckets:
            current = head
            while current is not None:
                result.append(current.key)
                current = current.next
        return result

    def values(self) -> list[Any]:
        """Return a list of all stored values."""
        result: list[Any] = []
        for head in self._buckets:
            current = head
            while current is not None:
                result.append(current.value)
                current = current.next
        return result

    def items(self) -> list[tuple[Any, Any]]:
        """Return a list of all (key, value) pairs."""
        result: list[tuple[Any, Any]] = []
        for head in self._buckets:
            current = head
            while current is not None:
                result.append((current.key, current.value))
                current = current.next
        return result
