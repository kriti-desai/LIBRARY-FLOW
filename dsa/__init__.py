"""
DSA Package for LIBRARY FLOW – Smart Library Resource Allocation & Simulation System.

This package contains manual implementations of core Data Structures and Algorithms:
- SinglyLinkedList: Book inventory management
- Queue: FIFO waiting list for book requests
- PriorityQueue: Binary heap for priority-based & fairness-aware allocation
- Stack: LIFO transaction history for undo support
- HashTable: Separate-chaining hash table for O(1) average book ID lookup
- Searching: Binary Search (sorted book IDs) & Linear Search (student lookup)
- Sorting: Merge Sort (sorting books by demand) & Bubble Sort (additional demo)
"""

from dsa.hash_table import HashTable
from dsa.linked_list import BookNode, SinglyLinkedList
from dsa.priority_queue import PriorityQueue
from dsa.queue import Queue, QueueNode
from dsa.searching import binary_search, linear_search
from dsa.sorting import bubble_sort, merge_sort
from dsa.stack import Stack, StackNode

__all__ = [
    "BookNode",
    "SinglyLinkedList",
    "QueueNode",
    "Queue",
    "PriorityQueue",
    "StackNode",
    "Stack",
    "HashTable",
    "binary_search",
    "linear_search",
    "merge_sort",
    "bubble_sort",
]
