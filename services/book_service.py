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
from services.constants import ConflictError, DuplicateError, NotFoundError, ValidationError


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
            self.inventory.append(record)
            self.book_index.put(record["book_id"], record)

    def export_books(self) -> list[dict[str, Any]]:
        """Export books from the SinglyLinkedList for JSON persistence."""
        return [dict(book) for book in self.inventory.to_list()]

    def add_book(
        self,
        book_id: str,
        title: str,
        author: str,
        category: str,
        total_copies: int,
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
            "created_at": _utc_now(),
        }
        self.inventory.append(book_record)
        self.book_index.put(clean_id, book_record)
        return dict(book_record)

    def get_book_ref(self, book_id: str) -> dict[str, Any]:
        """Return internal book record reference via O(1) HashTable lookup."""
        clean_id = str(book_id).strip()
        book = self.book_index.get(clean_id)
        if book is None:
            raise NotFoundError(f"Book '{clean_id}' not found.")
        return book

    def get_book(self, book_id: str) -> dict[str, Any]:
        """Return a copy of the book record via HashTable lookup."""
        return dict(self.get_book_ref(book_id))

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
        return dict(found) if found is not None else None

    def update_book(
        self,
        book_id: str,
        title: Optional[str] = None,
        author: Optional[str] = None,
        category: Optional[str] = None,
        total_copies: Optional[int] = None,
    ) -> dict[str, Any]:
        """Update book details while keeping total/available copy invariants intact."""
        book = self.get_book_ref(book_id)

        if title is not None:
            clean_title = str(title).strip()
            if not clean_title:
                raise ValidationError("Book title cannot be empty.")
            book["title"] = clean_title

        if author is not None:
            clean_author = str(author).strip()
            if not clean_author:
                raise ValidationError("Book author cannot be empty.")
            book["author"] = clean_author

        if category is not None:
            clean_category = str(category).strip()
            if not clean_category:
                raise ValidationError("Book category cannot be empty.")
            book["category"] = clean_category

        if total_copies is not None:
            if not isinstance(total_copies, int) or isinstance(total_copies, bool) or total_copies < 1:
                raise ValidationError("Total copies must be a positive integer (>= 1).")
            issued_copies = book["total_copies"] - book["available_copies"]
            if total_copies < issued_copies:
                raise ConflictError(
                    f"Cannot reduce total copies to {total_copies}; "
                    f"{issued_copies} copy/copies are currently issued."
                )
            book["total_copies"] = total_copies
            book["available_copies"] = total_copies - issued_copies

        # Ensure Linked List node stays synchronized (mutated in-place, also verify update)
        self.inventory.update(
            lambda b: b["book_id"] == book["book_id"],
            lambda _: book,
        )
        return dict(book)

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
        return dict(removed) if removed is not None else dict(book)

    def list_books(
        self,
        sort_by: str = "book_id",
        reverse: bool = False,
        algorithm: str = "merge",
    ) -> list[dict[str, Any]]:
        """
        Return all books sorted via manual Merge Sort or Bubble Sort.
        """
        records = [dict(b) for b in self.inventory.to_list()]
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
        """Search books by ID, title, author, or category."""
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
        ]
