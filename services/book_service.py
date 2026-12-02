"""
Book Inventory Management Service.

Uses manually implemented DSA modules:
- SinglyLinkedList: Primary in-memory container for book records.
- HashTable: O(1) average-time lookup index mapping `book_id -> book_record`.
- Merge Sort: Sorting books by demand (`request_count`) or by `book_id`.
- Bubble Sort: Additional sorting demonstration over book records.
- Binary Search: Searching sorted book records by `book_id`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from dsa import HashTable, SinglyLinkedList, bubble_sort, merge_sort
from dsa.searching import binary_search_item
from services.constants import (
    MAX_BOOK_DESCRIPTION_LENGTH,
    MAX_BOOK_TAG_LENGTH,
    MAX_BOOK_TAGS,
    MIN_PUBLISHED_YEAR,
    VALID_DIFFICULTY_LEVELS,
    ConflictError,
    DuplicateError,
    NotFoundError,
    ValidationError,
)

QR_BOOK_PREFIX = "LIBRARY-FLOW:BOOK:"
QR_NAMESPACE_PREFIX = "LIBRARY-FLOW:"
MAX_SCAN_PAYLOAD_LENGTH = 256
_UNSET = object()
_DIFFICULTY_BY_LOWER = {level.lower(): level for level in VALID_DIFFICULTY_LEVELS}


def _has_disallowed_control_chars(value: str, *, allow_newlines: bool = False) -> bool:
    for ch in value:
        code = ord(ch)
        if code == 127:
            return True
        if code < 32 and not (allow_newlines and ch in ("\n", "\r", "\t")):
            return True
    return False


def validate_book_description(description: Any) -> str:
    """Validate and normalize optional book description text."""
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValidationError("Book description must be a string.")
    if _has_disallowed_control_chars(description, allow_newlines=True):
        raise ValidationError("Book description contains invalid control characters.")
    cleaned = description.strip()
    if len(cleaned) > MAX_BOOK_DESCRIPTION_LENGTH:
        raise ValidationError(
            f"Book description cannot exceed {MAX_BOOK_DESCRIPTION_LENGTH} characters."
        )
    return cleaned


def validate_book_tags(tags: Any) -> list[str]:
    """
    Validate and normalize optional book tags.

    Accepts None, a list/tuple of strings, or a comma-separated string.
    Deduplicates case-insensitively while preserving first-seen casing and order.
    """
    if tags is None:
        return []

    raw_items: list[str]
    if isinstance(tags, str):
        stripped_str = tags.strip()
        if not stripped_str:
            return []
        if _has_disallowed_control_chars(stripped_str):
            raise ValidationError("Book tags contain invalid control characters.")
        raw_items = [part.strip() for part in stripped_str.split(",") if part.strip()]
    elif isinstance(tags, (list, tuple)):
        raw_items = []
        for item in tags:
            if not isinstance(item, str):
                raise ValidationError("Each book tag must be a string.")
            if _has_disallowed_control_chars(item):
                raise ValidationError("Book tag contains invalid control characters.")
            clean_item = item.strip()
            if not clean_item:
                raise ValidationError("Book tags list cannot contain empty values.")
            raw_items.append(clean_item)
    else:
        raise ValidationError("Book tags must be a list of strings or a comma-separated string.")

    deduped: list[str] = []
    seen_lower: set[str] = set()
    for tag in raw_items:
        if len(tag) > MAX_BOOK_TAG_LENGTH:
            raise ValidationError(
                f"Book tag '{tag[:20]}...' exceeds maximum length ({MAX_BOOK_TAG_LENGTH} characters)."
            )
        lowered = tag.lower()
        if lowered not in seen_lower:
            seen_lower.add(lowered)
            deduped.append(tag)

    if len(deduped) > MAX_BOOK_TAGS:
        raise ValidationError(f"Book cannot have more than {MAX_BOOK_TAGS} tags.")
    return deduped


def validate_book_difficulty(difficulty: Any) -> Optional[str]:
    """
    Validate optional difficulty level against supported values:
    Beginner, Intermediate, Advanced, Expert (empty/None allowed as unspecified).
    """
    if difficulty is None:
        return None
    if not isinstance(difficulty, str):
        raise ValidationError("Book difficulty must be a string.")
    if _has_disallowed_control_chars(difficulty):
        raise ValidationError("Book difficulty contains invalid control characters.")
    trimmed = difficulty.strip()
    if not trimmed:
        return None
    canonical = _DIFFICULTY_BY_LOWER.get(trimmed.lower())
    if canonical is None:
        allowed = ", ".join(VALID_DIFFICULTY_LEVELS)
        raise ValidationError(f"Invalid difficulty '{trimmed}'. Supported levels: {allowed}.")
    return canonical


def validate_published_year(published_year: Any) -> Optional[int]:
    """Validate optional integer publication year within a realistic historical range."""
    if published_year is None:
        return None
    if isinstance(published_year, bool):
        raise ValidationError("Published year must be a valid integer year.")
    if isinstance(published_year, str):
        trimmed = published_year.strip()
        if not trimmed:
            return None
        try:
            year_int = int(trimmed)
        except ValueError as exc:
            raise ValidationError("Published year must be a valid integer year.") from exc
    elif isinstance(published_year, int):
        year_int = published_year
    else:
        raise ValidationError("Published year must be a valid integer year.")

    max_year = datetime.now(timezone.utc).year + 1
    if year_int < MIN_PUBLISHED_YEAR or year_int > max_year:
        raise ValidationError(
            f"Published year must be between {MIN_PUBLISHED_YEAR} and {max_year}."
        )
    return year_int


def _copy_book_record(book: dict[str, Any]) -> dict[str, Any]:
    """Return a safe shallow-plus-tags copy of a book record with normalized defaults."""
    copied = dict(book)
    copied["description"] = copied.get("description") if isinstance(copied.get("description"), str) else ""
    copied["tags"] = list(copied.get("tags") or [])
    if "difficulty" not in copied:
        copied["difficulty"] = None
    if "published_year" not in copied:
        copied["published_year"] = None
    return copied


def parse_book_scan_payload(raw_payload: Any, *, source: str = "qr") -> dict[str, str]:
    """
    Parse and validate a scanned QR payload or manual book-ID fallback input.

    Supported formats:
    - QR (`source="qr"`): Must match `LIBRARY-FLOW:BOOK:<book_id>` (prefix matched
      case-insensitively; `<book_id>` trimmed and preserved).
    - Manual (`source="manual"`): Accepts either `LIBRARY-FLOW:BOOK:<book_id>`
      or a direct non-empty `<book_id>` string.
    """
    if source not in ("qr", "manual"):
        raise ValidationError("Scan source must be 'qr' or 'manual'.")
    if not isinstance(raw_payload, str):
        raise ValidationError("Scan payload must be a string.")
    if len(raw_payload) > MAX_SCAN_PAYLOAD_LENGTH:
        raise ValidationError(
            f"Scan payload exceeds maximum allowed length ({MAX_SCAN_PAYLOAD_LENGTH} characters)."
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_payload):
        raise ValidationError("Scan payload contains invalid control characters.")

    trimmed = raw_payload.strip()
    if not trimmed:
        raise ValidationError("Book identifier or QR code payload is required.")

    upper = trimmed.upper()
    if upper.startswith(QR_BOOK_PREFIX):
        book_id = trimmed[len(QR_BOOK_PREFIX):].strip()
        if not book_id:
            raise ValidationError(
                "QR code is missing a book identifier after 'LIBRARY-FLOW:BOOK:'."
            )
        return {
            "book_id": book_id,
            "format": "qr",
            "raw_payload": trimmed,
        }

    if upper.startswith(QR_NAMESPACE_PREFIX):
        raise ValidationError(
            "Unsupported LIBRARY FLOW QR type. Expected 'LIBRARY-FLOW:BOOK:<book_id>'."
        )

    if source == "qr":
        raise ValidationError(
            "Invalid QR code format. Expected 'LIBRARY-FLOW:BOOK:<book_id>'."
        )

    return {
        "book_id": trimmed,
        "format": "manual",
        "raw_payload": trimmed,
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class BookService:
    """Manages book inventory CRUD, search, and demand sorting using manual DSA."""

    def __init__(self) -> None:
        self.inventory = SinglyLinkedList()
        self.book_index = HashTable()

    def clear(self) -> None:
        self.inventory.clear()
        self.book_index.clear()

    def load_books(self, books: list[dict[str, Any]]) -> None:
        """Populate SinglyLinkedList and HashTable from persisted JSON records."""
        self.clear()
        for book in books:
            record = dict(book)
            record["description"] = validate_book_description(record.get("description"))
            record["tags"] = validate_book_tags(record.get("tags"))
            record["difficulty"] = validate_book_difficulty(record.get("difficulty"))
            record["published_year"] = validate_published_year(record.get("published_year"))
            self.inventory.append(record)
            self.book_index.put(record["book_id"], record)

    def export_books(self) -> list[dict[str, Any]]:
        """Export books from the SinglyLinkedList for JSON persistence."""
        return [_copy_book_record(book) for book in self.inventory.to_list()]

    def add_book(
        self,
        book_id: str,
        title: str,
        author: str,
        category: str,
        total_copies: int,
        *,
        description: Optional[str] = None,
        tags: Optional[Any] = None,
        difficulty: Optional[str] = None,
        published_year: Optional[Any] = None,
    ) -> dict[str, Any]:
        """Add a new book to both the SinglyLinkedList and HashTable index."""
        clean_id = str(book_id).strip()
        clean_title = str(title).strip()
        clean_author = str(author).strip()
        clean_category = str(category).strip() or "General"

        if not clean_id:
            raise ValidationError("Book ID is required.")
        if not clean_title:
            raise ValidationError("Book title is required.")
        if not clean_author:
            raise ValidationError("Book author is required.")
        if not isinstance(total_copies, int) or isinstance(total_copies, bool) or total_copies < 1:
            raise ValidationError("Total copies must be a positive integer (>= 1).")

        clean_description = validate_book_description(description)
        clean_tags = validate_book_tags(tags)
        clean_difficulty = validate_book_difficulty(difficulty)
        clean_published_year = validate_published_year(published_year)

        if self.book_index.contains(clean_id):
            raise DuplicateError(f"Book ID '{clean_id}' already exists.")

        book_record: dict[str, Any] = {
            "book_id": clean_id,
            "title": clean_title,
            "author": clean_author,
            "category": clean_category,
            "total_copies": total_copies,
            "available_copies": total_copies,
            "request_count": 0,
            "description": clean_description,
            "tags": clean_tags,
            "difficulty": clean_difficulty,
            "published_year": clean_published_year,
            "created_at": _utc_now(),
        }
        self.inventory.append(book_record)
        self.book_index.put(clean_id, book_record)
        return _copy_book_record(book_record)

    def get_book_ref(self, book_id: str) -> dict[str, Any]:
        """Return internal book record reference via O(1) HashTable lookup."""
        clean_id = str(book_id).strip()
        book = self.book_index.get(clean_id)
        if book is None:
            raise NotFoundError(f"Book '{clean_id}' not found.")
        return book

    def get_book(self, book_id: str) -> dict[str, Any]:
        """Return a copy of the book record via HashTable lookup."""
        return _copy_book_record(self.get_book_ref(book_id))

    def search_by_id_binary(self, book_id: str) -> Optional[dict[str, Any]]:
        """
        Demonstrate Binary Search over book records sorted by `book_id`
        using our manual Merge Sort.
        """
        clean_id = str(book_id).strip()
        if not clean_id:
            return None
        sorted_books = merge_sort(self.inventory.to_list(), key=lambda b: b["book_id"])
        found = binary_search_item(sorted_books, clean_id, key=lambda b: b["book_id"])
        return _copy_book_record(found) if found is not None else None

    def update_book(
        self,
        book_id: str,
        title: Optional[str] = None,
        author: Optional[str] = None,
        category: Optional[str] = None,
        total_copies: Optional[int] = None,
        *,
        description: Any = _UNSET,
        tags: Any = _UNSET,
        difficulty: Any = _UNSET,
        published_year: Any = _UNSET,
    ) -> dict[str, Any]:
        """Update book details while keeping total/available copy invariants intact."""
        book = self.get_book_ref(book_id)

        next_title = book["title"]
        if title is not None:
            clean_title = str(title).strip()
            if not clean_title:
                raise ValidationError("Book title cannot be empty.")
            next_title = clean_title

        next_author = book["author"]
        if author is not None:
            clean_author = str(author).strip()
            if not clean_author:
                raise ValidationError("Book author cannot be empty.")
            next_author = clean_author

        next_category = book["category"]
        if category is not None:
            clean_category = str(category).strip()
            if not clean_category:
                raise ValidationError("Book category cannot be empty.")
            next_category = clean_category

        next_total = book["total_copies"]
        next_available = book["available_copies"]
        if total_copies is not None:
            if not isinstance(total_copies, int) or isinstance(total_copies, bool) or total_copies < 1:
                raise ValidationError("Total copies must be a positive integer (>= 1).")
            issued_copies = book["total_copies"] - book["available_copies"]
            if total_copies < issued_copies:
                raise ConflictError(
                    f"Cannot reduce total copies to {total_copies}; "
                    f"{issued_copies} copy/copies are currently issued."
                )
            next_total = total_copies
            next_available = total_copies - issued_copies

        next_description = (
            validate_book_description(description)
            if description is not _UNSET
            else book.get("description", "")
        )
        next_tags = (
            validate_book_tags(tags)
            if tags is not _UNSET
            else list(book.get("tags") or [])
        )
        next_difficulty = (
            validate_book_difficulty(difficulty)
            if difficulty is not _UNSET
            else book.get("difficulty")
        )
        next_published_year = (
            validate_published_year(published_year)
            if published_year is not _UNSET
            else book.get("published_year")
        )

        # Apply validated updates atomically so a validation failure never leaves partial mutations
        book["title"] = next_title
        book["author"] = next_author
        book["category"] = next_category
        book["total_copies"] = next_total
        book["available_copies"] = next_available
        book["description"] = next_description
        book["tags"] = next_tags
        book["difficulty"] = next_difficulty
        book["published_year"] = next_published_year

        # Ensure Linked List node stays synchronized (mutated in-place, also verify update)
        self.inventory.update(
            lambda b: b["book_id"] == book["book_id"],
            lambda _: book,
        )
        return _copy_book_record(book)

    def delete_book(self, book_id: str) -> dict[str, Any]:
        """
        Delete a book from both SinglyLinkedList and HashTable.
        Refuses deletion if any copy is currently borrowed.
        """
        book = self.get_book_ref(book_id)
        issued_copies = book["total_copies"] - book["available_copies"]
        if issued_copies > 0:
            raise ConflictError(
                f"Cannot delete book '{book['book_id']}'; "
                f"{issued_copies} copy/copies are currently borrowed."
            )

        removed = self.inventory.delete(lambda b: b["book_id"] == book["book_id"])
        self.book_index.delete(book["book_id"])
        return _copy_book_record(removed) if removed is not None else _copy_book_record(book)

    def list_books(
        self,
        sort_by: str = "book_id",
        reverse: bool = False,
        algorithm: str = "merge",
    ) -> list[dict[str, Any]]:
        """
        Return all books sorted via manual Merge Sort or Bubble Sort.
        """
        records = [_copy_book_record(b) for b in self.inventory.to_list()]
        allowed_fields = {"book_id", "title", "author", "category", "request_count", "available_copies", "total_copies"}
        field = sort_by if sort_by in allowed_fields else "book_id"

        key_fn = (
            (lambda b: str(b[field]).lower())
            if field in {"title", "author", "category", "book_id"}
            else (lambda b: b[field])
        )

        if algorithm == "bubble":
            return bubble_sort(records, key=key_fn, reverse=reverse)
        return merge_sort(records, key=key_fn, reverse=reverse)

    def get_books_by_demand(self) -> list[dict[str, Any]]:
        """Return books sorted in descending order of demand using manual Merge Sort."""
        return self.list_books(sort_by="request_count", reverse=True, algorithm="merge")

    def search_books(self, query: str) -> list[dict[str, Any]]:
        """Search books by ID, title, author, category, description, or tags."""
        q = str(query).strip().lower()
        all_books = self.list_books(sort_by="book_id", algorithm="merge")
        if not q:
            return all_books
        return [
            book
            for book in all_books
            if q in book["book_id"].lower()
            or q in book["title"].lower()
            or q in book["author"].lower()
            or q in book["category"].lower()
            or q in (book.get("description") or "").lower()
            or any(q in str(tag).lower() for tag in (book.get("tags") or []))
        ]
