"""Shared constants, policy definitions, and domain exceptions for LIBRARY FLOW."""

from __future__ import annotations

# Allocation Strategies
POLICY_FIFO = "FIFO"
POLICY_PRIORITY = "PRIORITY"
POLICY_FAIRNESS = "FAIRNESS"
VALID_POLICIES = (POLICY_FIFO, POLICY_PRIORITY, POLICY_FAIRNESS)

# Request Lifecycle Statuses
STATUS_ALLOCATED = "ALLOCATED"
STATUS_WAITING = "WAITING"
STATUS_RETURNED = "RETURNED"
STATUS_CANCELLED = "CANCELLED"

# Transaction Types pushed to the manual Undo Stack / History Log
TX_ISSUE = "ISSUE"
TX_WAITLIST = "WAITLIST"
TX_RETURN = "RETURN"
TX_UNDO = "UNDO"

# Defaults & Fairness Aging Parameters
DEFAULT_BORROWING_LIMIT = 3
DEFAULT_STUDENT_PRIORITY = 3  # 1 = High, 2 = Medium, 3 = Standard
MIN_PRIORITY = 1
MAX_PRIORITY = 5
FAIRNESS_AGING_RATE = 0.5  # Priority reduction per waiting tick


class LibraryError(ValueError):
    """Base domain exception for library business rule violations."""


class ValidationError(LibraryError):
    """Raised when input arguments fail validation."""


class NotFoundError(LibraryError):
    """Raised when a requested book, student, or allocation does not exist."""


class DuplicateError(LibraryError):
    """Raised on duplicate IDs or duplicate active book requests."""


class BorrowingLimitError(LibraryError):
    """Raised when a student exceeds their maximum allowed simultaneous borrowings."""


class ConflictError(LibraryError):
    """Raised when an operation conflicts with current state (e.g. deleting issued book)."""


class EmptyUndoStackError(LibraryError):
    """Raised when attempting to undo with no reversible transactions on the stack."""
