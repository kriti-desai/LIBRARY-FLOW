"""
Manual Searching Algorithms for LIBRARY FLOW.

Implementations:
1. Binary Search (`binary_search`, `binary_search_item`):
   - Searches sorted book records by `book_id` in O(log n) time.
   - Precondition: input sequence must be sorted in ascending order of the
     comparison key (e.g., via `merge_sort`).
2. Linear Search (`linear_search`, `linear_search_item`, `linear_search_all`):
   - Sequentially scans student records in O(n) time for student lookup by
     ID, name, or department.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence, TypeVar

T = TypeVar("T")


def _identity(item: Any) -> Any:
    return item


def binary_search(
    sorted_records: Sequence[T],
    target: Any,
    key: Optional[Callable[[T], Any]] = None,
) -> int:
    """
    Iterative Binary Search over a sequence sorted in ascending order of `key`.

    Args:
        sorted_records: Sequence already sorted in ascending order by `key`.
        target: Target key value to locate (e.g., a book_id string).
        key: Optional extractor function mapping a record to its comparable key.

    Returns:
        Zero-based index of the matching record, or -1 if not found.

    Complexity:
        Time: O(log n), Space: O(1)
    """
    extract = key if key is not None else _identity
    low = 0
    high = len(sorted_records) - 1

    while low <= high:
        mid = low + (high - low) // 2
        mid_val = extract(sorted_records[mid])

        if mid_val == target:
            return mid
        if mid_val < target:
            low = mid + 1
        else:
            high = mid - 1

    return -1


def binary_search_item(
    sorted_records: Sequence[T],
    target: Any,
    key: Optional[Callable[[T], Any]] = None,
) -> Optional[T]:
    """Return the matched record via Binary Search, or None if not found."""
    idx = binary_search(sorted_records, target, key=key)
    return sorted_records[idx] if idx != -1 else None


def linear_search(
    records: Sequence[T],
    target: Any = None,
    key: Optional[Callable[[T], Any]] = None,
    predicate: Optional[Callable[[T], bool]] = None,
) -> int:
    """
    Sequential Linear Search for locating student or general records.

    Args:
        records: Sequence of records to scan.
        target: Target value to match against `key(record)` (ignored if `predicate` given).
        key: Optional extractor function for record comparison.
        predicate: Optional boolean predicate for custom matching (e.g., partial name).

    Returns:
        Index of the first matching record, or -1 if not found.

    Complexity:
        Time: O(n), Space: O(1)
    """
    extract = key if key is not None else _identity

    for index in range(len(records)):
        item = records[index]
        if predicate is not None:
            if predicate(item):
                return index
        else:
            if extract(item) == target:
                return index

    return -1


def linear_search_item(
    records: Sequence[T],
    target: Any = None,
    key: Optional[Callable[[T], Any]] = None,
    predicate: Optional[Callable[[T], bool]] = None,
) -> Optional[T]:
    """Return the first matching record via Linear Search, or None if not found."""
    idx = linear_search(records, target=target, key=key, predicate=predicate)
    return records[idx] if idx != -1 else None


def linear_search_all(
    records: Sequence[T],
    target: Any = None,
    key: Optional[Callable[[T], Any]] = None,
    predicate: Optional[Callable[[T], bool]] = None,
) -> list[T]:
    """Return all records matching `predicate` or `key(record) == target` via Linear Search."""
    extract = key if key is not None else _identity
    matches: list[T] = []

    for index in range(len(records)):
        item = records[index]
        if predicate is not None:
            if predicate(item):
                matches.append(item)
        else:
            if extract(item) == target:
                matches.append(item)

    return matches
