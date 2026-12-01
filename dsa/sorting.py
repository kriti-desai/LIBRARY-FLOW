"""
Manual Sorting Algorithms for LIBRARY FLOW.

Implementations:
1. Merge Sort (`merge_sort`):
   - Divide-and-conquer stable sort with guaranteed O(n log n) time complexity.
   - Used to sort books by demand (`request_count`) for analytics and to sort
     books by `book_id` prior to running Binary Search.
2. Bubble Sort (`bubble_sort`):
   - Comparison-based stable sort with early-termination optimization.
   - O(n^2) worst/average time, O(n) best case on already-sorted input.
   - Provided as an additional sorting demonstration (e.g., for educational
     comparison against Merge Sort).

Neither implementation delegates to Python's built-in `sorted()` or `list.sort()`.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence, TypeVar

T = TypeVar("T")


def _identity(item: Any) -> Any:
    return item


def _comes_before(left_key: Any, right_key: Any, reverse: bool) -> bool:
    """Preserve stability: equal keys keep left element ahead of right element."""
    if reverse:
        return left_key >= right_key
    return left_key <= right_key


def _merge(
    left: list[T],
    right: list[T],
    extract: Callable[[T], Any],
    reverse: bool,
) -> list[T]:
    """Merge two sorted sublists into a single sorted list in O(n) time."""
    merged: list[T] = []
    i = 0
    j = 0
    len_left = len(left)
    len_right = len(right)

    while i < len_left and j < len_right:
        left_val = extract(left[i])
        right_val = extract(right[j])
        if _comes_before(left_val, right_val, reverse):
            merged.append(left[i])
            i += 1
        else:
            merged.append(right[j])
            j += 1

    while i < len_left:
        merged.append(left[i])
        i += 1

    while j < len_right:
        merged.append(right[j])
        j += 1

    return merged


def merge_sort(
    records: Sequence[T],
    key: Optional[Callable[[T], Any]] = None,
    reverse: bool = False,
) -> list[T]:
    """
    Manually implemented recursive Merge Sort.

    Args:
        records: Input sequence to sort (returned as a new sorted list).
        key: Optional key extractor function.
        reverse: If True, sort in descending order (e.g., highest demand first).

    Returns:
        A new list containing all items in sorted order.

    Complexity:
        Time: O(n log n) in best, average, and worst cases.
        Space: O(n) auxiliary space.
    """
    n = len(records)
    if n <= 1:
        return list(records)

    extract = key if key is not None else _identity
    mid = n // 2
    left_sorted = merge_sort(records[:mid], key=extract, reverse=reverse)
    right_sorted = merge_sort(records[mid:], key=extract, reverse=reverse)
    return _merge(left_sorted, right_sorted, extract, reverse)


def bubble_sort(
    records: Sequence[T],
    key: Optional[Callable[[T], Any]] = None,
    reverse: bool = False,
) -> list[T]:
    """
    Manually implemented Bubble Sort with early-exit optimization.

    Args:
        records: Input sequence to sort (returned as a new sorted list).
        key: Optional key extractor function.
        reverse: If True, sort in descending order.

    Returns:
        A new list containing all items in sorted order.

    Complexity:
        Time: O(n^2) average/worst, O(n) best case (already sorted).
        Space: O(n) for the output copy (O(1) extra working variables).
    """
    arr = list(records)
    n = len(arr)
    if n <= 1:
        return arr

    extract = key if key is not None else _identity

    for pass_idx in range(n - 1):
        swapped = False
        for i in range(0, n - 1 - pass_idx):
            curr_val = extract(arr[i])
            next_val = extract(arr[i + 1])
            should_swap = (curr_val < next_val) if reverse else (curr_val > next_val)
            if should_swap:
                arr[i], arr[i + 1] = arr[i + 1], arr[i]
                swapped = True
        if not swapped:
            # Already sorted; exit early
            break

    return arr
