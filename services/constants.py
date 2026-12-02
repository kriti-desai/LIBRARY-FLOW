"""Shared constants, policy definitions, and domain exceptions for LIBRARY FLOW."""

from __future__ import annotations

from typing import Any, Optional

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
DEFAULT_BORROW_DURATION_DAYS = 14
DUE_SOON_THRESHOLD_DAYS = 2
DEFAULT_STUDENT_PRIORITY = 3  # 1 = High, 2 = Medium, 3 = Standard
MIN_PRIORITY = 1
MAX_PRIORITY = 5
FAIRNESS_AGING_RATE = 0.5  # Priority reduction per waiting tick

# User Roles & Authentication Defaults
ROLE_ADMIN = "ADMIN"
ROLE_STUDENT = "STUDENT"
VALID_ROLES = (ROLE_ADMIN, ROLE_STUDENT)
MIN_PASSWORD_LENGTH = 8
DEFAULT_SESSION_LIFETIME_MINUTES = 60

# Due Date Tracking Statuses
DUE_STATUS_ON_TIME = "ON_TIME"
DUE_STATUS_DUE_SOON = "DUE_SOON"
DUE_STATUS_DUE_TODAY = "DUE_TODAY"
DUE_STATUS_OVERDUE = "OVERDUE"

# Automatic Due-Date Reminder Stages & Defaults
REMINDER_STAGE_2_DAYS = "DUE_IN_2_DAYS"
REMINDER_STAGE_1_DAY = "DUE_IN_1_DAY"
REMINDER_STAGE_DUE_TODAY = "DUE_TODAY"
REMINDER_STAGE_OVERDUE = "OVERDUE"
VALID_REMINDER_STAGES = (
    REMINDER_STAGE_2_DAYS,
    REMINDER_STAGE_1_DAY,
    REMINDER_STAGE_DUE_TODAY,
    REMINDER_STAGE_OVERDUE,
)
DEFAULT_OVERDUE_REMINDER_INTERVAL_DAYS = 3
DEFAULT_REMINDER_CHECK_INTERVAL_SECONDS = 3600

# Optional Book Metadata Validation Constants
DIFFICULTY_BEGINNER = "Beginner"
DIFFICULTY_INTERMEDIATE = "Intermediate"
DIFFICULTY_ADVANCED = "Advanced"
DIFFICULTY_EXPERT = "Expert"
VALID_DIFFICULTY_LEVELS = (
    DIFFICULTY_BEGINNER,
    DIFFICULTY_INTERMEDIATE,
    DIFFICULTY_ADVANCED,
    DIFFICULTY_EXPERT,
)
MAX_BOOK_DESCRIPTION_LENGTH = 2000
MAX_BOOK_TAGS = 20
MAX_BOOK_TAG_LENGTH = 50
MIN_PUBLISHED_YEAR = 1000

# Student Preferences, Favorites, Ratings & Search History Constants (Phase 2)
MAX_PREFERRED_CATEGORIES = 20
MAX_PREFERRED_CATEGORY_LENGTH = 50
MAX_INTEREST_KEYWORDS = 25
MAX_INTEREST_KEYWORD_LENGTH = 50
MAX_FAVORITE_BOOKS = 100
MAX_RECENT_SEARCHES = 15
MAX_SEARCH_QUERY_LENGTH = 100
MIN_BOOK_RATING = 1
MAX_BOOK_RATING = 5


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

    def __init__(self, message: str, *, details: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.details = details


class EmptyUndoStackError(LibraryError):
    """Raised when attempting to undo with no reversible transactions on the stack."""


class ForbiddenError(LibraryError):
    """Raised when an operation attempts unauthorized cross-student access."""


class UnauthorizedError(LibraryError):
    """Raised when authentication is required or credentials are invalid."""
