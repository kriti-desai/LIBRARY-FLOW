"""
Student Preferences, Favorites, Ratings & Search History Service (Phase 2).

Manages student-scoped preferences (all book categories, interest keywords,
optional preferred difficulty), personal favorite books, 1-5 star ratings
with anonymized aggregate summaries, and bounded recent-search history.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from dsa import HashTable
from services.book_service import _UNSET, _has_disallowed_control_chars, validate_book_difficulty
from services.constants import (
    MAX_BOOK_RATING,
    MAX_FAVORITE_BOOKS,
    MAX_INTEREST_KEYWORD_LENGTH,
    MAX_INTEREST_KEYWORDS,
    MAX_PREFERRED_CATEGORIES,
    MAX_PREFERRED_CATEGORY_LENGTH,
    MAX_RECENT_SEARCHES,
    MAX_SEARCH_QUERY_LENGTH,
    MIN_BOOK_RATING,
    DuplicateError,
    NotFoundError,
    ValidationError,
)
from services.library_service import LibraryService


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_string_list(
    raw_value: Any,
    *,
    field_label: str,
    max_items: int,
    max_length: int,
) -> list[str]:
    """Validate and deduplicate a list/tuple of strings or comma-separated string."""
    if raw_value is None:
        return []

    raw_items: list[str]
    if isinstance(raw_value, str):
        stripped = raw_value.strip()
        if not stripped:
            return []
        if _has_disallowed_control_chars(stripped):
            raise ValidationError(f"{field_label} contain invalid control characters.")
        raw_items = [part.strip() for part in stripped.split(",") if part.strip()]
    elif isinstance(raw_value, (list, tuple)):
        raw_items = []
        for item in raw_value:
            if not isinstance(item, str):
                raise ValidationError(f"Each entry in {field_label.lower()} must be a string.")
            if _has_disallowed_control_chars(item):
                raise ValidationError(f"{field_label} contain invalid control characters.")
            clean_item = item.strip()
            if not clean_item:
                raise ValidationError(f"{field_label} cannot contain empty values.")
            raw_items.append(clean_item)
    else:
        raise ValidationError(
            f"{field_label} must be a list of strings or a comma-separated string."
        )

    deduped: list[str] = []
    seen_lower: set[str] = set()
    for item in raw_items:
        if len(item) > max_length:
            raise ValidationError(
                f"Entry '{item[:20]}...' in {field_label.lower()} exceeds maximum length ({max_length} characters)."
            )
        lowered = item.lower()
        if lowered not in seen_lower:
            seen_lower.add(lowered)
            deduped.append(item)

    if len(deduped) > max_items:
        raise ValidationError(f"{field_label} cannot contain more than {max_items} items.")
    return deduped


def validate_book_rating(rating: Any) -> int:
    """Validate an integer star rating between MIN_BOOK_RATING (1) and MAX_BOOK_RATING (5)."""
    if isinstance(rating, bool):
        raise ValidationError(
            f"Rating must be an integer between {MIN_BOOK_RATING} and {MAX_BOOK_RATING}."
        )
    if isinstance(rating, str):
        trimmed = rating.strip()
        if not trimmed:
            raise ValidationError("Rating is required.")
        try:
            rating_int = int(trimmed)
        except ValueError as exc:
            raise ValidationError(
                f"Rating must be an integer between {MIN_BOOK_RATING} and {MAX_BOOK_RATING}."
            ) from exc
    elif isinstance(rating, int):
        rating_int = rating
    else:
        raise ValidationError(
            f"Rating must be an integer between {MIN_BOOK_RATING} and {MAX_BOOK_RATING}."
        )

    if rating_int < MIN_BOOK_RATING or rating_int > MAX_BOOK_RATING:
        raise ValidationError(
            f"Rating must be between {MIN_BOOK_RATING} and {MAX_BOOK_RATING}."
        )
    return rating_int


def validate_search_term(query: Any) -> str:
    """Validate and sanitize a student's search query before recording history."""
    if not isinstance(query, str):
        raise ValidationError("Search query must be a string.")
    if _has_disallowed_control_chars(query):
        raise ValidationError("Search query contains invalid control characters.")
    cleaned = " ".join(query.strip().split())
    if not cleaned:
        raise ValidationError("Search query cannot be empty.")
    if len(cleaned) > MAX_SEARCH_QUERY_LENGTH:
        raise ValidationError(
            f"Search query cannot exceed {MAX_SEARCH_QUERY_LENGTH} characters."
        )
    return cleaned


def _copy_preference_record(student_id: str, raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    src = raw or {}
    return {
        "student_id": student_id,
        "preferred_categories": list(src.get("preferred_categories") or []),
        "interest_keywords": list(src.get("interest_keywords") or []),
        "preferred_difficulty": src.get("preferred_difficulty"),
        "favorite_book_ids": list(src.get("favorite_book_ids") or []),
        "recent_searches": list(src.get("recent_searches") or []),
        "updated_at": src.get("updated_at"),
    }


class PreferenceService:
    """Manages student-isolated preferences, favorites, ratings, and bounded search history."""

    def __init__(self, library_service: LibraryService) -> None:
        self.library = library_service

    def _get_or_init_pref_ref(self, student_id: str) -> dict[str, Any]:
        pref = self.library.student_preferences.get(student_id)
        if pref is None:
            pref = {
                "preferred_categories": [],
                "interest_keywords": [],
                "preferred_difficulty": None,
                "favorite_book_ids": [],
                "recent_searches": [],
                "updated_at": None,
            }
            self.library.student_preferences[student_id] = pref
        return pref

    # ------------------------------------------------------------------
    # Student Preferences
    # ------------------------------------------------------------------
    def get_preferences(self, student_id: str) -> dict[str, Any]:
        """Return strictly the target student's own preferences and favorites."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            copied = _copy_preference_record(sid, self.library.student_preferences.get(sid))
            valid_favorites = [
                bid
                for bid in copied["favorite_book_ids"]
                if self.library.books.book_index.contains(bid)
            ]
            return {
                "student_id": sid,
                "preferred_categories": copied["preferred_categories"],
                "interest_keywords": copied["interest_keywords"],
                "preferred_difficulty": copied["preferred_difficulty"],
                "favorite_book_ids": valid_favorites,
                "updated_at": copied["updated_at"],
            }

    def update_preferences(
        self,
        student_id: str,
        *,
        preferred_categories: Any = _UNSET,
        interest_keywords: Any = _UNSET,
        preferred_difficulty: Any = _UNSET,
        favorite_book_ids: Any = _UNSET,
    ) -> dict[str, Any]:
        """Validate and atomically update the student's preferences."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            existing = _copy_preference_record(sid, self.library.student_preferences.get(sid))

            next_categories = (
                _validate_string_list(
                    preferred_categories,
                    field_label="Preferred categories",
                    max_items=MAX_PREFERRED_CATEGORIES,
                    max_length=MAX_PREFERRED_CATEGORY_LENGTH,
                )
                if preferred_categories is not _UNSET
                else existing["preferred_categories"]
            )
            next_keywords = (
                _validate_string_list(
                    interest_keywords,
                    field_label="Interest keywords",
                    max_items=MAX_INTEREST_KEYWORDS,
                    max_length=MAX_INTEREST_KEYWORD_LENGTH,
                )
                if interest_keywords is not _UNSET
                else existing["interest_keywords"]
            )
            next_difficulty = (
                validate_book_difficulty(preferred_difficulty)
                if preferred_difficulty is not _UNSET
                else existing["preferred_difficulty"]
            )

            next_favorites = existing["favorite_book_ids"]
            if favorite_book_ids is not _UNSET:
                if favorite_book_ids is None:
                    next_favorites = []
                else:
                    if not isinstance(favorite_book_ids, (list, tuple)):
                        raise ValidationError("Favorite book IDs must be a list of strings.")
                    validated_favs: list[str] = []
                    seen_favs: set[str] = set()
                    for raw_bid in favorite_book_ids:
                        if not isinstance(raw_bid, str) or not raw_bid.strip():
                            raise ValidationError("Each favorite book ID must be a non-empty string.")
                        book = self.library.books.get_book_ref(raw_bid.strip())
                        canon_bid = book["book_id"]
                        if canon_bid not in seen_favs:
                            seen_favs.add(canon_bid)
                            validated_favs.append(canon_bid)
                    if len(validated_favs) > MAX_FAVORITE_BOOKS:
                        raise ValidationError(
                            f"Favorites cannot exceed {MAX_FAVORITE_BOOKS} books."
                        )
                    next_favorites = validated_favs

            now = _utc_now()
            pref_ref = self._get_or_init_pref_ref(sid)
            pref_ref["preferred_categories"] = next_categories
            pref_ref["interest_keywords"] = next_keywords
            pref_ref["preferred_difficulty"] = next_difficulty
            pref_ref["favorite_book_ids"] = next_favorites
            pref_ref["updated_at"] = now
            self.library.save()

            return {
                "student_id": sid,
                "preferred_categories": list(next_categories),
                "interest_keywords": list(next_keywords),
                "preferred_difficulty": next_difficulty,
                "favorite_book_ids": list(next_favorites),
                "updated_at": now,
            }

    # ------------------------------------------------------------------
    # Student-Specific Favorites
    # ------------------------------------------------------------------
    def get_favorites(self, student_id: str) -> dict[str, Any]:
        """Return only the student's favorite book IDs and safe book summaries."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            pref = self.library.student_preferences.get(sid) or {}
            fav_ids = list(pref.get("favorite_book_ids") or [])
            books = []
            for bid in fav_ids:
                book = self.library.books.book_index.get(bid)
                if book is not None:
                    books.append(self.library.books.get_book(bid))
            return {
                "student_id": sid,
                "favorite_book_ids": [b["book_id"] for b in books],
                "favorites": books,
                "count": len(books),
            }

    def add_favorite(self, student_id: str, book_id: Any) -> dict[str, Any]:
        """Add an existing book to the student's personal favorites, preventing duplicates."""
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        clean_bid = book_id.strip()

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            book = self.library.books.get_book_ref(clean_bid)
            canon_bid = book["book_id"]

            pref_ref = self._get_or_init_pref_ref(sid)
            favs = pref_ref.get("favorite_book_ids") or []
            if canon_bid in favs:
                raise DuplicateError(f"Book '{canon_bid}' is already in your favorites.")
            if len(favs) >= MAX_FAVORITE_BOOKS:
                raise ValidationError(f"Favorites cannot exceed {MAX_FAVORITE_BOOKS} books.")

            favs.append(canon_bid)
            pref_ref["favorite_book_ids"] = favs
            pref_ref["updated_at"] = _utc_now()
            self.library.save()
            return self.get_favorites(sid)

    def remove_favorite(self, student_id: str, book_id: Any) -> dict[str, Any]:
        """Remove a book from the student's personal favorites."""
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        clean_bid = book_id.strip()

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            pref_ref = self.library.student_preferences.get(sid)
            favs = (pref_ref or {}).get("favorite_book_ids") or []
            if clean_bid not in favs:
                raise NotFoundError(f"Book '{clean_bid}' is not in your favorites.")

            pref_ref["favorite_book_ids"] = [bid for bid in favs if bid != clean_bid]
            pref_ref["updated_at"] = _utc_now()
            self.library.save()
            return self.get_favorites(sid)

    # ------------------------------------------------------------------
    # Book Ratings & Anonymized Aggregation
    # ------------------------------------------------------------------
    def _build_anonymized_summary(self, book_id: str) -> dict[str, Any]:
        total_score = 0
        count = 0
        for rec in self.library.book_ratings:
            if rec.get("book_id") == book_id:
                total_score += int(rec["rating"])
                count += 1
        return {
            "book_id": book_id,
            "average_rating": round(total_score / count, 2) if count > 0 else None,
            "rating_count": count,
        }

    def rate_book(self, student_id: str, book_id: Any, rating: Any) -> dict[str, Any]:
        """Create or update the authenticated student's 1-5 rating for a book."""
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        clean_bid = book_id.strip()
        rating_val = validate_book_rating(rating)

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            book = self.library.books.get_book_ref(clean_bid)
            canon_bid = book["book_id"]
            now = _utc_now()

            existing = next(
                (
                    rec
                    for rec in self.library.book_ratings
                    if rec.get("student_id") == sid and rec.get("book_id") == canon_bid
                ),
                None,
            )
            if existing is not None:
                existing["rating"] = rating_val
                existing["updated_at"] = now
                created = False
            else:
                self.library.book_ratings.append(
                    {
                        "student_id": sid,
                        "book_id": canon_bid,
                        "rating": rating_val,
                        "updated_at": now,
                    }
                )
                created = True

            self.library.save()
            return {
                "book_id": canon_bid,
                "rating": rating_val,
                "updated_at": now,
                "created": created,
                "summary": self._build_anonymized_summary(canon_bid),
            }

    def delete_rating(self, student_id: str, book_id: Any) -> dict[str, Any]:
        """Remove the authenticated student's own rating for a book."""
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        clean_bid = book_id.strip()

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            self.library.books.get_book_ref(clean_bid)

            idx = next(
                (
                    i
                    for i, rec in enumerate(self.library.book_ratings)
                    if rec.get("student_id") == sid and rec.get("book_id") == clean_bid
                ),
                -1,
            )
            if idx == -1:
                raise NotFoundError(f"No rating found for book '{clean_bid}'.")

            self.library.book_ratings.pop(idx)
            self.library.save()
            return {
                "deleted": True,
                "book_id": clean_bid,
                "summary": self._build_anonymized_summary(clean_bid),
            }

    def get_student_ratings(self, student_id: str) -> dict[str, Any]:
        """Return strictly the calling student's own ratings alongside anonymized book summaries."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            own = []
            for rec in self.library.book_ratings:
                if rec.get("student_id") != sid:
                    continue
                bid = rec["book_id"]
                book = self.library.books.book_index.get(bid)
                if book is None:
                    continue
                own.append(
                    {
                        "book_id": bid,
                        "book_title": book["title"],
                        "rating": rec["rating"],
                        "updated_at": rec.get("updated_at"),
                        "summary": self._build_anonymized_summary(bid),
                    }
                )
            return {
                "student_id": sid,
                "ratings": own,
                "count": len(own),
            }

    def get_book_rating_summary(
        self,
        book_id: str,
        *,
        viewer_student_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Return anonymized aggregate rating data for a book.
        If `viewer_student_id` is supplied (authenticated student's own ID),
        also includes `my_rating` without exposing any other student's rating or identity.
        """
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        clean_bid = book_id.strip()

        with self.library.state_lock:
            book = self.library.books.get_book_ref(clean_bid)
            canon_bid = book["book_id"]
            summary = self._build_anonymized_summary(canon_bid)
            if viewer_student_id:
                my_rec = next(
                    (
                        rec
                        for rec in self.library.book_ratings
                        if rec.get("student_id") == viewer_student_id
                        and rec.get("book_id") == canon_bid
                    ),
                    None,
                )
                summary["my_rating"] = my_rec["rating"] if my_rec is not None else None
            return summary

    def get_all_book_rating_summaries(self) -> dict[str, Any]:
        """Return anonymized rating summaries aggregated via manual HashTable for all books."""
        with self.library.state_lock:
            totals = HashTable()
            counts = HashTable()
            for rec in self.library.book_ratings:
                bid = rec.get("book_id")
                if not bid:
                    continue
                totals.put(bid, (totals.get(bid) or 0) + int(rec["rating"]))
                counts.put(bid, (counts.get(bid) or 0) + 1)

            summaries = []
            for book in self.library.books.list_books():
                bid = book["book_id"]
                cnt = counts.get(bid) or 0
                tot = totals.get(bid) or 0
                summaries.append(
                    {
                        "book_id": bid,
                        "average_rating": round(tot / cnt, 2) if cnt > 0 else None,
                        "rating_count": cnt,
                    }
                )
            return {"ratings": summaries, "count": len(summaries)}

    # ------------------------------------------------------------------
    # Bounded Privacy-Conscious Recent Search History
    # ------------------------------------------------------------------
    def get_search_history(self, student_id: str) -> dict[str, Any]:
        """Return the authenticated student's own bounded recent searches."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            pref = self.library.student_preferences.get(sid) or {}
            searches = list(pref.get("recent_searches") or [])
            return {
                "student_id": sid,
                "recent_searches": searches,
                "count": len(searches),
                "max_entries": MAX_RECENT_SEARCHES,
            }

    def record_search(self, student_id: str, query: Any) -> dict[str, Any]:
        """Sanitize, deduplicate (case-insensitive), bound to MAX_RECENT_SEARCHES, and persist."""
        clean_query = validate_search_term(query)

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            pref_ref = self._get_or_init_pref_ref(sid)
            existing = list(pref_ref.get("recent_searches") or [])
            lowered = clean_query.lower()
            deduped = [clean_query] + [item for item in existing if item.lower() != lowered]
            bounded = deduped[:MAX_RECENT_SEARCHES]

            pref_ref["recent_searches"] = bounded
            pref_ref["updated_at"] = _utc_now()
            self.library.save()
            return {
                "student_id": sid,
                "recent_searches": list(bounded),
                "count": len(bounded),
                "max_entries": MAX_RECENT_SEARCHES,
            }

    def clear_search_history(self, student_id: str) -> dict[str, Any]:
        """Clear the authenticated student's own recent search history."""
        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            pref_ref = self.library.student_preferences.get(sid)
            prev_count = len((pref_ref or {}).get("recent_searches") or [])
            if pref_ref is not None:
                pref_ref["recent_searches"] = []
                pref_ref["updated_at"] = _utc_now()
                self.library.save()
            return {
                "student_id": sid,
                "recent_searches": [],
                "cleared_count": prev_count,
            }
