"""
Personalized Book Recommendation & Discovery Service (Phase 3).

Provides a deterministic, explainable, 100% local recommendation engine using
the project's manual `HashTable` and `merge_sort` DSA modules across all book
categories (technical and non-technical), without any external AI APIs.

Strictly protects student privacy: recommendations and reading statuses are
scoped to the requesting student, and ratings/co-borrowing signals are used only
in anonymized aggregate form.
"""

from __future__ import annotations

import math
import re
from typing import Any, Optional

from dsa import HashTable, merge_sort
from services.constants import (
    STATUS_ALLOCATED,
    STATUS_RETURNED,
    STATUS_WAITING,
    TX_RETURN,
    ValidationError,
)
from services.library_service import LibraryService
from services.preference_service import PreferenceService


_TOKEN_RE = re.compile(r"[a-z0-9]+")

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "with",
    }
)

# Bidirectional & multi-domain related-category affinities covering STEM, Humanities, Fiction & Business
_RELATED_CATEGORIES: dict[str, tuple[str, ...]] = {
    "fiction": ("novels", "literature", "science fiction", "sci-fi", "fantasy", "classics"),
    "novels": ("fiction", "literature", "classics", "history", "biographies"),
    "literature": ("fiction", "novels", "classics", "history", "biographies", "philosophy"),
    "classics": ("fiction", "novels", "literature", "history", "philosophy"),
    "science fiction": ("fiction", "sci-fi", "science", "technology", "ai/ml"),
    "sci-fi": ("fiction", "science fiction", "science", "technology", "ai/ml"),
    "fantasy": ("fiction", "novels", "literature"),
    "science": ("mathematics", "technology", "ai/ml", "physics", "biology", "science fiction"),
    "technology": ("programming", "software eng", "systems", "networks", "databases", "algorithms", "ai/ml", "science"),
    "programming": ("software eng", "algorithms", "systems", "databases", "technology", "ai/ml"),
    "algorithms": ("programming", "mathematics", "ai/ml", "software eng", "technology"),
    "systems": ("networks", "databases", "programming", "software eng", "technology"),
    "databases": ("systems", "programming", "ai/ml", "technology", "algorithms"),
    "networks": ("systems", "technology", "programming", "security"),
    "software eng": ("programming", "systems", "technology", "algorithms", "business"),
    "ai/ml": ("mathematics", "algorithms", "science", "technology", "programming", "databases"),
    "mathematics": ("algorithms", "ai/ml", "science", "economics", "physics"),
    "economics": ("business", "finance", "history", "mathematics", "self-development"),
    "business": ("economics", "finance", "self-development", "biographies", "software eng"),
    "finance": ("economics", "business", "mathematics", "self-development"),
    "history": ("biographies", "literature", "economics", "philosophy", "novels"),
    "biographies": ("history", "self-development", "business", "literature", "novels"),
    "self-development": ("business", "biographies", "psychology", "economics", "philosophy"),
    "psychology": ("self-development", "science", "literature", "biographies"),
    "philosophy": ("literature", "history", "self-development", "mathematics"),
}

# Department hints strictly used as a gentle cold-start baseline
_DEPARTMENT_CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "cse": ("algorithms", "systems", "programming", "software eng", "databases", "networks", "ai/ml"),
    "it": ("programming", "software eng", "databases", "networks", "systems", "technology"),
    "ai&ds": ("ai/ml", "mathematics", "algorithms", "databases", "science"),
    "ai": ("ai/ml", "mathematics", "algorithms", "science"),
    "ece": ("networks", "systems", "technology", "mathematics", "science"),
    "eee": ("systems", "technology", "mathematics", "science"),
    "mech": ("science", "mathematics", "technology", "business"),
    "me": ("science", "mathematics", "technology", "business"),
    "economics": ("economics", "business", "finance", "mathematics", "history"),
    "business": ("business", "economics", "finance", "self-development", "biographies"),
    "commerce": ("economics", "business", "finance"),
    "history": ("history", "biographies", "literature", "economics"),
    "literature": ("literature", "fiction", "novels", "history", "biographies"),
    "english": ("literature", "fiction", "novels", "biographies"),
    "mathematics": ("mathematics", "algorithms", "ai/ml", "science", "economics"),
    "science": ("science", "mathematics", "technology", "biographies"),
}


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    return [
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 2 and tok not in _STOPWORDS
    ]


def _normalize_category(category: Optional[str]) -> str:
    return (category or "").strip().lower()


def _related_categories_for(category: Optional[str]) -> set[str]:
    norm = _normalize_category(category)
    if not norm:
        return set()
    related = set(_RELATED_CATEGORIES.get(norm, ()))
    for key, targets in _RELATED_CATEGORIES.items():
        if norm in targets:
            related.add(key)
    related.discard(norm)
    return related


def _build_book_term_weights(book: dict[str, Any]) -> dict[str, float]:
    """Compute weighted local token map for a single book across all metadata fields."""
    weights: dict[str, float] = {}

    def _add_tokens(tokens: list[str], w: float) -> None:
        for tok in tokens:
            weights[tok] = weights.get(tok, 0.0) + w

    _add_tokens(_tokenize(book.get("category", "")), 3.0)
    for tag in book.get("tags") or []:
        _add_tokens(_tokenize(str(tag)), 2.5)
    _add_tokens(_tokenize(book.get("title", "")), 2.0)
    _add_tokens(_tokenize(book.get("author", "")), 1.5)
    _add_tokens(_tokenize(book.get("description", "")), 1.0)
    return weights


def _vector_cosine(
    vec_a: dict[str, float],
    vec_b: dict[str, float],
    idf: dict[str, float],
) -> float:
    """Compute IDF-weighted cosine similarity in [0.0, 1.0] without external libraries."""
    if not vec_a or not vec_b:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for term, wt in vec_a.items():
        w = wt * idf.get(term, 1.0)
        norm_a += w * w
        if term in vec_b:
            dot += w * (vec_b[term] * idf.get(term, 1.0))
    for term, wt in vec_b.items():
        w = wt * idf.get(term, 1.0)
        norm_b += w * w
    if norm_a <= 0.0 or norm_b <= 0.0 or dot <= 0.0:
        return 0.0
    return min(1.0, dot / (math.sqrt(norm_a) * math.sqrt(norm_b)))


class RecommendationService:
    """
    Explainable, privacy-preserving personalized recommendation and discovery engine.
    """

    def __init__(
        self,
        library_service: LibraryService,
        preference_service: PreferenceService,
    ) -> None:
        self.library = library_service
        self.preferences = preference_service

    # ------------------------------------------------------------------
    # Internal Indexing & Anonymized Signals
    # ------------------------------------------------------------------
    def _build_corpus_vectors(
        self, books: list[dict[str, Any]]
    ) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
        term_vecs: dict[str, dict[str, float]] = {}
        doc_freq: dict[str, int] = {}
        for book in books:
            bid = book["book_id"]
            vec = _build_book_term_weights(book)
            term_vecs[bid] = vec
            for term in vec:
                doc_freq[term] = doc_freq.get(term, 0) + 1

        total_docs = max(1, len(books))
        idf = {
            term: math.log((total_docs + 1.0) / (df + 1.0)) + 1.0
            for term, df in doc_freq.items()
        }
        return term_vecs, idf

    def _build_anonymized_ratings_table(self) -> HashTable:
        """Aggregate ratings into a manual HashTable without keeping student identities."""
        totals = HashTable()
        counts = HashTable()
        for rec in self.library.book_ratings:
            bid = rec.get("book_id")
            if not bid:
                continue
            totals.put(bid, (totals.get(bid) or 0) + int(rec["rating"]))
            counts.put(bid, (counts.get(bid) or 0) + 1)

        summaries = HashTable()
        for book in self.library.books.list_books():
            bid = book["book_id"]
            cnt = counts.get(bid) or 0
            tot = totals.get(bid) or 0
            summaries.put(
                bid,
                {
                    "average_rating": round(tot / cnt, 2) if cnt > 0 else None,
                    "rating_count": cnt,
                },
            )
        return summaries

    def _build_anonymized_borrowers_by_book(self) -> HashTable:
        """
        Build internal `book_id -> set[student_id]` solely for anonymized
        item-to-item Jaccard similarity. Never exposed in responses.
        """
        borrowers = HashTable()
        for req in self.library.requests:
            if req.get("status") in (STATUS_ALLOCATED, STATUS_RETURNED, STATUS_WAITING):
                bid = req.get("book_id")
                sid = req.get("student_id")
                if bid and sid:
                    existing = borrowers.get(bid)
                    if existing is None:
                        borrowers.put(bid, {sid})
                    else:
                        existing.add(sid)
        for alloc in self.library.active_allocations:
            bid = alloc.get("book_id")
            sid = alloc.get("student_id")
            if bid and sid:
                existing = borrowers.get(bid)
                if existing is None:
                    borrowers.put(bid, {sid})
                else:
                    existing.add(sid)
        for tx in self.library.transactions:
            if tx.get("type") == TX_RETURN:
                bid = tx.get("book_id")
                sid = tx.get("student_id")
                if bid and sid:
                    existing = borrowers.get(bid)
                    if existing is None:
                        borrowers.put(bid, {sid})
                    else:
                        existing.add(sid)
        return borrowers

    def _build_student_context(self, student_id: str) -> dict[str, Any]:
        """Collect all reading status sets & preferences for ONE student inside HashTables."""
        student = self.library.students.get_student(student_id)
        sid = student["student_id"]

        reading_tables = self.library.collect_student_reading_tables(sid)
        active_ids = reading_tables["active_ids"]
        waitlisted_ids = reading_tables["waitlisted_ids"]
        returned_ids = reading_tables["returned_ids"]
        favorite_ids = HashTable()
        own_ratings = HashTable()

        pref = self.library.student_preferences.get(sid) or {}
        for bid in pref.get("favorite_book_ids") or []:
            if self.library.books.book_index.contains(bid):
                favorite_ids.put(bid, True)

        for rec in self.library.book_ratings:
            if rec.get("student_id") == sid:
                own_ratings.put(rec["book_id"], int(rec["rating"]))

        return {
            "student": student,
            "active_ids": active_ids,
            "waitlisted_ids": waitlisted_ids,
            "returned_ids": returned_ids,
            "favorite_ids": favorite_ids,
            "own_ratings": own_ratings,
            "preferred_categories": list(pref.get("preferred_categories") or []),
            "interest_keywords": list(pref.get("interest_keywords") or []),
            "preferred_difficulty": pref.get("preferred_difficulty"),
            "favorite_book_ids": [
                bid
                for bid in (pref.get("favorite_book_ids") or [])
                if self.library.books.book_index.contains(bid)
            ],
            "recent_searches": list(pref.get("recent_searches") or []),
        }

    def _compute_book_pair_similarity(
        self,
        source_book: dict[str, Any],
        candidate_book: dict[str, Any],
        term_vecs: dict[str, dict[str, float]],
        idf: dict[str, float],
        borrowers_table: HashTable,
    ) -> tuple[float, list[str]]:
        """Score similarity between two books and capture truthful reason strings."""
        src_id = source_book["book_id"]
        cand_id = candidate_book["book_id"]
        score = 0.0
        reasons: list[str] = []

        src_cat = _normalize_category(source_book.get("category"))
        cand_cat = _normalize_category(candidate_book.get("category"))
        if src_cat and cand_cat == src_cat:
            score += 3.5
            reasons.append(f"Same category: {candidate_book['category']}")
        elif src_cat and cand_cat in _related_categories_for(src_cat):
            score += 1.8
            reasons.append(f"Related category to {source_book['category']}")

        src_author = (source_book.get("author") or "").strip().lower()
        cand_author = (candidate_book.get("author") or "").strip().lower()
        if src_author and src_author == cand_author:
            score += 2.2
            reasons.append(f"By the same author: {candidate_book['author']}")

        src_tags = {str(t).strip().lower(): str(t).strip() for t in (source_book.get("tags") or []) if str(t).strip()}
        cand_tags = {str(t).strip().lower(): str(t).strip() for t in (candidate_book.get("tags") or []) if str(t).strip()}
        shared_tag_keys = sorted(set(src_tags) & set(cand_tags))
        if shared_tag_keys:
            score += min(3.0, 1.5 * len(shared_tag_keys))
            shared_labels = ", ".join(cand_tags[k] for k in shared_tag_keys[:3])
            reasons.append(f"Shares tags: {shared_labels}")

        cosine = _vector_cosine(term_vecs.get(src_id, {}), term_vecs.get(cand_id, {}), idf)
        if cosine > 0.05:
            score += 4.0 * cosine
            if not shared_tag_keys and not reasons:
                reasons.append(f"Similar topic and content to '{source_book['title']}'")
            elif cosine >= 0.25:
                reasons.append(f"Strong content similarity with '{source_book['title']}'")

        src_borrowers = borrowers_table.get(src_id) or set()
        cand_borrowers = borrowers_table.get(cand_id) or set()
        if src_borrowers and cand_borrowers:
            overlap = len(src_borrowers & cand_borrowers)
            if overlap > 0:
                union_size = len(src_borrowers | cand_borrowers)
                jaccard = overlap / union_size if union_size > 0 else 0.0
                score += 2.5 * jaccard
                reasons.append("Frequently borrowed alongside this title")

        return round(score, 4), reasons

    def _format_discovery_book(
        self,
        book: dict[str, Any],
        *,
        score: float,
        reasons: list[str],
        ratings_table: HashTable,
        ctx: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        bid = book["book_id"]
        rating_summary = ratings_table.get(bid) or {"average_rating": None, "rating_count": 0}
        entry: dict[str, Any] = {
            **book,
            "score": round(score, 3),
            "reasons": reasons,
            "average_rating": rating_summary["average_rating"],
            "rating_count": rating_summary["rating_count"],
        }
        if ctx is not None:
            entry["is_favorite"] = ctx["favorite_ids"].contains(bid)
            entry["my_rating"] = ctx["own_ratings"].get(bid)
            entry["reading_status"] = (
                "BORROWED"
                if ctx["active_ids"].contains(bid)
                else "WAITLISTED"
                if ctx["waitlisted_ids"].contains(bid)
                else "RETURNED"
                if ctx["returned_ids"].contains(bid)
                else "UNREAD"
            )
        return entry

    # ------------------------------------------------------------------
    # Public API: Similar Books (Content + Anonymized Co-Borrowing)
    # ------------------------------------------------------------------
    def get_similar_books(
        self,
        book_id: str,
        *,
        limit: int = 6,
        viewer_student_id: Optional[str] = None,
        include_unavailable: bool = True,
    ) -> dict[str, Any]:
        """Return books most similar to `book_id` using category, tags, content, author, and anonymized co-borrowing."""
        if not isinstance(book_id, str) or not book_id.strip():
            raise ValidationError("Book ID is required.")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 50:
            raise ValidationError("Limit must be an integer between 1 and 50.")

        with self.library.state_lock:
            source_book = self.library.books.get_book(book_id.strip())
            all_books = self.library.books.list_books(sort_by="book_id", algorithm="merge")
            term_vecs, idf = self._build_corpus_vectors(all_books)
            ratings_table = self._build_anonymized_ratings_table()
            borrowers_table = self._build_anonymized_borrowers_by_book()
            ctx = (
                self._build_student_context(viewer_student_id)
                if viewer_student_id
                else None
            )

            scored: list[dict[str, Any]] = []
            for cand in all_books:
                if cand["book_id"] == source_book["book_id"]:
                    continue
                if not include_unavailable and int(cand["available_copies"]) <= 0:
                    continue
                pair_score, pair_reasons = self._compute_book_pair_similarity(
                    source_book, cand, term_vecs, idf, borrowers_table
                )
                if pair_score <= 0.0:
                    continue
                rating_info = ratings_table.get(cand["book_id"]) or {"average_rating": None, "rating_count": 0}
                total_score = pair_score
                if rating_info["average_rating"] and rating_info["average_rating"] >= 4.0:
                    total_score += 0.3
                scored.append(
                    self._format_discovery_book(
                        cand,
                        score=total_score,
                        reasons=pair_reasons,
                        ratings_table=ratings_table,
                        ctx=ctx,
                    )
                )

            ranked = merge_sort(
                scored,
                key=lambda item: (
                    -float(item["score"]),
                    -int(item["available_copies"]),
                    -int(item["request_count"]),
                    item["book_id"],
                ),
            )[:limit]

            return {
                "source_book": source_book,
                "similar_books": ranked,
                "count": len(ranked),
            }

    # ------------------------------------------------------------------
    # Public API: Personalized Recommendations
    # ------------------------------------------------------------------
    def get_personalized_recommendations(
        self,
        student_id: str,
        *,
        limit: int = 10,
        include_unavailable: bool = False,
        include_already_read: bool = False,
        category: Optional[str] = None,
    ) -> dict[str, Any]:
        """Compute deterministic, explainable personalized recommendations for the authenticated student."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 50:
            raise ValidationError("Limit must be an integer between 1 and 50.")

        with self.library.state_lock:
            return self._compute_recommendations_locked(
                student_id=student_id,
                limit=limit,
                include_unavailable=include_unavailable,
                include_already_read=include_already_read,
                category=category,
            )

    def _compute_recommendations_locked(
        self,
        student_id: str,
        *,
        limit: int = 10,
        include_unavailable: bool = False,
        include_already_read: bool = False,
        category: Optional[str] = None,
        ctx: Optional[dict[str, Any]] = None,
        all_books: Optional[list[dict[str, Any]]] = None,
        term_vecs: Optional[dict[str, dict[str, float]]] = None,
        idf: Optional[dict[str, float]] = None,
        ratings_table: Optional[HashTable] = None,
        borrowers_table: Optional[HashTable] = None,
    ) -> dict[str, Any]:
        if ctx is None:
            ctx = self._build_student_context(student_id)
        if all_books is None:
            all_books = self.library.books.list_books(sort_by="book_id", algorithm="merge")
        if term_vecs is None or idf is None:
            term_vecs, idf = self._build_corpus_vectors(all_books)
        if ratings_table is None:
            ratings_table = self._build_anonymized_ratings_table()
        if borrowers_table is None:
            borrowers_table = self._build_anonymized_borrowers_by_book()

        # Collect student seed books: favorites, active/returned borrows, and positively-rated books
        positive_seed_books: list[tuple[dict[str, Any], float, str]] = []
        negative_categories: set[str] = set()
        liked_categories: dict[str, str] = {}
        seen_seed_weights: dict[str, tuple[dict[str, Any], float, str]] = {}

        for book in all_books:
            bid = book["book_id"]
            my_rating = ctx["own_ratings"].get(bid)
            is_fav = ctx["favorite_ids"].contains(bid)
            is_borrowed = ctx["active_ids"].contains(bid) or ctx["returned_ids"].contains(bid)

            # Negative rating signal (1-2 stars) prevents praising that book as a positive anchor
            if my_rating is not None and my_rating <= 2 and not is_fav:
                norm_c = _normalize_category(book.get("category"))
                if norm_c:
                    negative_categories.add(norm_c)
                continue

            weight = 0.0
            source_kind = ""
            if is_fav:
                weight += 1.35
                source_kind = "favorite"
            if is_borrowed:
                weight += 1.0
                source_kind = source_kind or "history"
            if my_rating is not None and my_rating >= 4:
                weight += 0.65 if my_rating == 5 else 0.45
                source_kind = source_kind or "rating"
                liked_categories[_normalize_category(book.get("category"))] = book["category"]
            elif my_rating == 3:
                weight += 0.25
                source_kind = source_kind or "rating"

            if weight > 0.0:
                seen_seed_weights[bid] = (book, weight, source_kind)
                if is_fav or is_borrowed:
                    liked_categories[_normalize_category(book.get("category"))] = book["category"]

        positive_seed_books = list(seen_seed_weights.values())

        pref_cat_map = {
            _normalize_category(c): c for c in ctx["preferred_categories"] if _normalize_category(c)
        }
        pref_cat_related: dict[str, str] = {}
        for norm_c, display_c in pref_cat_map.items():
            for rel in _related_categories_for(norm_c):
                pref_cat_related.setdefault(rel, display_c)

        interest_kws = [kw for kw in ctx["interest_keywords"] if kw.strip()]
        recent_searches = [q for q in ctx["recent_searches"] if q.strip()]
        pref_diff = ctx["preferred_difficulty"]

        has_personal_signals = bool(
            positive_seed_books or pref_cat_map or interest_kws or recent_searches or pref_diff
        )

        dept_raw = (ctx["student"].get("department") or "").strip()
        dept_norm = dept_raw.lower()
        dept_hints = set(_DEPARTMENT_CATEGORY_HINTS.get(dept_norm, ()))
        cat_filter = _normalize_category(category)

        excluded_borrowed_or_waitlisted = 0
        excluded_already_read = 0
        excluded_unavailable = 0
        candidates: list[dict[str, Any]] = []

        for book in all_books:
            bid = book["book_id"]
            if cat_filter and _normalize_category(book.get("category")) != cat_filter:
                continue
            if ctx["active_ids"].contains(bid) or ctx["waitlisted_ids"].contains(bid):
                excluded_borrowed_or_waitlisted += 1
                continue
            if not include_already_read and ctx["returned_ids"].contains(bid):
                excluded_already_read += 1
                continue
            if not include_unavailable and int(book["available_copies"]) <= 0:
                excluded_unavailable += 1
                continue

            score = 0.0
            reason_candidates: list[tuple[float, str]] = []

            cand_cat_display = book.get("category", "General")
            cand_cat = _normalize_category(cand_cat_display)
            cand_text_blob = " ".join(
                [
                    book.get("title", ""),
                    book.get("author", ""),
                    cand_cat_display,
                    " ".join(str(t) for t in (book.get("tags") or [])),
                    book.get("description", ""),
                ]
            ).lower()
            cand_tokens = set(term_vecs.get(bid, {}).keys())

            # 1. Explicit Preferred Category & Related Category Match
            if cand_cat in pref_cat_map:
                pts = 4.2
                score += pts
                reason_candidates.append(
                    (pts, f"Matches your preferred category: {cand_cat_display}")
                )
            elif cand_cat in pref_cat_related:
                pts = 1.9
                score += pts
                reason_candidates.append(
                    (pts, f"Related to your interest in {pref_cat_related[cand_cat]}")
                )

            # 2. Interest Keywords Matching (supports arbitrary topics/categories)
            matched_kw: Optional[str] = None
            kw_score = 0.0
            for kw in interest_kws:
                kw_low = kw.strip().lower()
                kw_toks = set(_tokenize(kw_low))
                if kw_low in cand_text_blob:
                    kw_score += 2.6
                    if matched_kw is None:
                        matched_kw = kw
                elif kw_toks and kw_toks.issubset(cand_tokens):
                    kw_score += 2.0
                    if matched_kw is None:
                        matched_kw = kw
                elif kw_toks and (kw_toks & cand_tokens):
                    kw_score += 1.0
                    if matched_kw is None:
                        matched_kw = kw
            if kw_score > 0.0 and matched_kw:
                capped_kw = min(4.0, kw_score)
                score += capped_kw
                reason_candidates.append(
                    (capped_kw, f"Matches your interest in {matched_kw}")
                )

            # 3. Favorites, Borrowing History & Student Ratings Seed Similarity
            best_fav_contrib = 0.0
            best_fav_title = ""
            best_hist_contrib = 0.0
            best_hist_title = ""
            best_rate_contrib = 0.0
            best_rate_title = ""

            for seed_book, seed_weight, seed_kind in positive_seed_books:
                pair_score, _ = self._compute_book_pair_similarity(
                    seed_book, book, term_vecs, idf, borrowers_table
                )
                if pair_score <= 0.0:
                    continue
                weighted_pair = min(4.5, pair_score * 0.65 * seed_weight)
                score += weighted_pair
                if seed_kind == "favorite" and weighted_pair > best_fav_contrib:
                    best_fav_contrib = weighted_pair
                    best_fav_title = seed_book["title"]
                elif seed_kind == "history" and weighted_pair > best_hist_contrib:
                    best_hist_contrib = weighted_pair
                    best_hist_title = seed_book["title"]
                elif seed_kind == "rating" and weighted_pair > best_rate_contrib:
                    best_rate_contrib = weighted_pair
                    best_rate_title = seed_book["title"]

            if best_fav_contrib > 0.0:
                reason_candidates.append(
                    (best_fav_contrib, f"Based on your favorite book '{best_fav_title}'")
                )
            if best_hist_contrib > 0.0:
                reason_candidates.append(
                    (best_hist_contrib, f"Similar to '{best_hist_title}' from your borrowing history")
                )
            if best_rate_contrib > 0.0:
                reason_candidates.append(
                    (best_rate_contrib, f"Similar to '{best_rate_title}', which you rated highly")
                )

            # 4. Negative rating penalty for unfavored/unpreferred categories
            if cand_cat in negative_categories and cand_cat not in pref_cat_map and cand_cat not in liked_categories:
                score -= 2.0

            # 5. Recent Search History (optional signal, weighted modestly)
            matched_search: Optional[str] = None
            search_score = 0.0
            for idx_s, term in enumerate(recent_searches):
                t_low = term.strip().lower()
                t_toks = set(_tokenize(t_low))
                recency_factor = max(0.4, 1.0 - (idx_s * 0.06))
                if t_low in cand_text_blob:
                    s_pts = 1.6 * recency_factor
                    search_score += s_pts
                    if matched_search is None:
                        matched_search = term
                elif t_toks and (t_toks & cand_tokens):
                    overlap_ratio = len(t_toks & cand_tokens) / len(t_toks)
                    s_pts = 1.2 * overlap_ratio * recency_factor
                    search_score += s_pts
                    if matched_search is None:
                        matched_search = term
            if search_score > 0.0 and matched_search:
                capped_search = min(2.4, search_score)
                score += capped_search
                reason_candidates.append(
                    (capped_search, f"Related to your recent search '{matched_search}'")
                )

            # 6. Preferred Difficulty alignment
            if pref_diff and book.get("difficulty") == pref_diff:
                pts = 1.2
                score += pts
                reason_candidates.append(
                    (pts, f"Matches your preferred {pref_diff} level")
                )

            # 7. Cold-Start Department Affinity
            if cand_cat in dept_hints or (
                dept_norm and (dept_norm in cand_cat or dept_norm in cand_text_blob)
            ):
                pts = 1.6 if not has_personal_signals else 0.7
                score += pts
                if not has_personal_signals or not reason_candidates:
                    reason_candidates.append(
                        (pts, f"Aligned with your {dept_raw} department")
                    )

            # 8. Anonymized Community Rating & Demand Signals
            rating_info = ratings_table.get(bid) or {"average_rating": None, "rating_count": 0}
            avg_r = rating_info["average_rating"]
            r_cnt = rating_info["rating_count"]
            if avg_r is not None and r_cnt > 0 and avg_r >= 3.5:
                pts = min(1.5, ((avg_r - 3.0) * 0.55) + min(0.4, 0.1 * r_cnt))
                score += pts
                if avg_r >= 4.0:
                    reason_candidates.append(
                        (pts, f"Highly rated by library readers ({avg_r}/5)")
                    )

            req_cnt = int(book.get("request_count") or 0)
            if req_cnt > 0:
                pts = min(1.0, 0.45 * math.log1p(req_cnt))
                score += pts
                if not reason_candidates:
                    reason_candidates.append((pts, "Popular book among library readers"))

            if int(book.get("available_copies") or 0) > 0:
                score += 0.25

            # Order reasons deterministically by contribution weight descending via merge_sort
            sorted_reasons = merge_sort(
                reason_candidates,
                key=lambda pair: (-pair[0], pair[1]),
            )
            final_reasons: list[str] = []
            seen_r: set[str] = set()
            for _, text in sorted_reasons:
                if text not in seen_r:
                    seen_r.add(text)
                    final_reasons.append(text)
                if len(final_reasons) >= 3:
                    break
            if not final_reasons:
                final_reasons.append("Available in the library catalog")

            candidates.append(
                self._format_discovery_book(
                    book,
                    score=score,
                    reasons=final_reasons,
                    ratings_table=ratings_table,
                    ctx=ctx,
                )
            )

        ranked = merge_sort(
            candidates,
            key=lambda item: (
                -float(item["score"]),
                -int(item["available_copies"]),
                -int(item["request_count"]),
                item["book_id"],
            ),
        )[:limit]

        return {
            "student_id": ctx["student"]["student_id"],
            "cold_start": not has_personal_signals,
            "recommendations": ranked,
            "count": len(ranked),
            "filters_applied": {
                "include_unavailable": include_unavailable,
                "include_already_read": include_already_read,
                "category": category or None,
                "excluded_borrowed_or_waitlisted": excluded_borrowed_or_waitlisted,
                "excluded_already_read": excluded_already_read,
                "excluded_unavailable": excluded_unavailable,
            },
        }

    # ------------------------------------------------------------------
    # Public API: Full Discovery Feed (6 Sections)
    # ------------------------------------------------------------------
    def get_discovery_feed(
        self,
        student_id: str,
        *,
        limit: int = 8,
    ) -> dict[str, Any]:
        """
        Build backend data for all 6 Phase 3 Discovery sections:
        - Recommended for You
        - Similar Books (anchored to student's strongest favorite/borrowed book)
        - Explore Categories
        - Recently Added to Inventory (created_at, distinct from publication year)
        - Discover Something New
        - Popular Books
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 30:
            raise ValidationError("Limit must be an integer between 1 and 30.")

        with self.library.state_lock:
            ctx = self._build_student_context(student_id)
            all_books = self.library.books.list_books(sort_by="book_id", algorithm="merge")
            term_vecs, idf = self._build_corpus_vectors(all_books)
            ratings_table = self._build_anonymized_ratings_table()
            borrowers_table = self._build_anonymized_borrowers_by_book()

            # 1. Recommended for You (reuse precomputed corpus tables & context)
            rec_payload = self._compute_recommendations_locked(
                student_id=student_id,
                limit=limit,
                include_unavailable=False,
                include_already_read=False,
                ctx=ctx,
                all_books=all_books,
                term_vecs=term_vecs,
                idf=idf,
                ratings_table=ratings_table,
                borrowers_table=borrowers_table,
            )

            # 2. Similar Books anchored to student's top positive book (if any)
            anchor_book: Optional[dict[str, Any]] = None
            best_anchor_weight = -1.0
            for book in all_books:
                bid = book["book_id"]
                my_r = ctx["own_ratings"].get(bid)
                if my_r is not None and my_r <= 2 and not ctx["favorite_ids"].contains(bid):
                    continue
                w = 0.0
                if ctx["favorite_ids"].contains(bid):
                    w += 3.0
                if ctx["active_ids"].contains(bid):
                    w += 2.0
                if ctx["returned_ids"].contains(bid):
                    w += 1.5
                if my_r is not None and my_r >= 4:
                    w += float(my_r) * 0.5
                if w > best_anchor_weight:
                    best_anchor_weight = w
                    anchor_book = book

            similar_items: list[dict[str, Any]] = []
            if anchor_book is not None:
                sim_scored = []
                for cand in all_books:
                    if cand["book_id"] == anchor_book["book_id"]:
                        continue
                    pair_score, pair_reasons = self._compute_book_pair_similarity(
                        anchor_book, cand, term_vecs, idf, borrowers_table
                    )
                    if pair_score > 0.0:
                        sim_scored.append(
                            self._format_discovery_book(
                                cand,
                                score=pair_score,
                                reasons=pair_reasons,
                                ratings_table=ratings_table,
                                ctx=ctx,
                            )
                        )
                similar_items = merge_sort(
                    sim_scored,
                    key=lambda item: (-float(item["score"]), -int(item["available_copies"]), item["book_id"]),
                )[:limit]

            # 3. Explore Categories (via manual HashTable)
            cat_buckets = HashTable()
            preferred_cat_set = {_normalize_category(c) for c in ctx["preferred_categories"]}
            for book in all_books:
                cat_name = (book.get("category") or "General").strip() or "General"
                norm_cat = _normalize_category(cat_name)
                bucket = cat_buckets.get(norm_cat)
                if bucket is None:
                    bucket = {"category": cat_name, "books": []}
                    cat_buckets.put(norm_cat, bucket)
                bucket["books"].append(book)

            explore_categories: list[dict[str, Any]] = []
            for norm_cat, bucket in cat_buckets.items():
                cat_books = bucket["books"]
                avail_count = sum(1 for b in cat_books if int(b["available_copies"]) > 0)
                rated_vals = [
                    (ratings_table.get(b["book_id"]) or {}).get("average_rating")
                    for b in cat_books
                ]
                non_null_ratings = [r for r in rated_vals if r is not None]
                avg_cat_rating = (
                    round(sum(non_null_ratings) / len(non_null_ratings), 2)
                    if non_null_ratings
                    else None
                )
                formatted_samples = merge_sort(
                    [
                        self._format_discovery_book(
                            b,
                            score=float(b.get("request_count") or 0),
                            reasons=[f"Category: {bucket['category']}"],
                            ratings_table=ratings_table,
                            ctx=ctx,
                        )
                        for b in cat_books
                    ],
                    key=lambda item: (-int(item["available_copies"]), -int(item["request_count"]), item["book_id"]),
                )[:4]
                explore_categories.append(
                    {
                        "category": bucket["category"],
                        "book_count": len(cat_books),
                        "available_count": avail_count,
                        "average_rating": avg_cat_rating,
                        "is_preferred": norm_cat in preferred_cat_set,
                        "books": formatted_samples,
                    }
                )
            explore_categories = merge_sort(
                explore_categories,
                key=lambda c: (0 if c["is_preferred"] else 1, -int(c["book_count"]), c["category"].lower()),
            )

            # 4. Recently Added to Inventory (strictly created_at, NOT published_year)
            sorted_recent = merge_sort(
                [dict(b) for b in all_books],
                key=lambda b: (b.get("created_at") or "", b["book_id"]),
                reverse=True,
            )[:limit]
            recently_added = [
                self._format_discovery_book(
                    b,
                    score=1.0,
                    reasons=["Recently added to library inventory"],
                    ratings_table=ratings_table,
                    ctx=ctx,
                )
                for b in sorted_recent
            ]

            # 5. Discover Something New (unexplored available categories)
            familiar_categories = set(preferred_cat_set)
            familiar_authors: set[str] = set()
            for b in all_books:
                bid = b["book_id"]
                if (
                    ctx["active_ids"].contains(bid)
                    or ctx["returned_ids"].contains(bid)
                    or ctx["waitlisted_ids"].contains(bid)
                    or ctx["favorite_ids"].contains(bid)
                ):
                    familiar_categories.add(_normalize_category(b.get("category")))
                    familiar_authors.add((b.get("author") or "").strip().lower())

            novel_candidates: list[dict[str, Any]] = []
            for b in all_books:
                bid = b["book_id"]
                if int(b["available_copies"]) <= 0:
                    continue
                if (
                    ctx["active_ids"].contains(bid)
                    or ctx["waitlisted_ids"].contains(bid)
                    or ctx["returned_ids"].contains(bid)
                    or ctx["favorite_ids"].contains(bid)
                ):
                    continue
                b_cat_norm = _normalize_category(b.get("category"))
                b_auth_norm = (b.get("author") or "").strip().lower()
                if b_cat_norm in familiar_categories:
                    continue
                rating_info = ratings_table.get(bid) or {"average_rating": None, "rating_count": 0}
                avg_r = rating_info["average_rating"]
                novel_score = 2.0
                reasons = [f"Explore a new category: {b['category']}"]
                if b_auth_norm and b_auth_norm not in familiar_authors:
                    novel_score += 0.5
                if avg_r is not None and avg_r >= 4.0:
                    novel_score += (avg_r - 3.0)
                    reasons.append(f"Highly rated by readers ({avg_r}/5)")
                elif int(b.get("request_count") or 0) > 0:
                    novel_score += 0.4 * math.log1p(int(b["request_count"]))
                    reasons.append("Popular outside your usual categories")

                novel_candidates.append(
                    self._format_discovery_book(
                        b,
                        score=novel_score,
                        reasons=reasons,
                        ratings_table=ratings_table,
                        ctx=ctx,
                    )
                )

            discover_new = merge_sort(
                novel_candidates,
                key=lambda item: (-float(item["score"]), -int(item["available_copies"]), item["book_id"]),
            )[:limit]

            # 6. Popular Books (demand + anonymized ratings)
            popular_candidates = []
            for b in all_books:
                bid = b["book_id"]
                req_cnt = int(b.get("request_count") or 0)
                rating_info = ratings_table.get(bid) or {"average_rating": None, "rating_count": 0}
                avg_r = rating_info["average_rating"] or 0.0
                r_cnt = rating_info["rating_count"]
                pop_score = float(req_cnt) + (0.5 * avg_r if r_cnt > 0 else 0.0)
                reasons = []
                if req_cnt > 0:
                    reasons.append(f"Requested {req_cnt} time(s) by library readers")
                if r_cnt > 0 and rating_info["average_rating"] is not None:
                    reasons.append(
                        f"Rated {rating_info['average_rating']}/5 ({r_cnt} review(s))"
                    )
                if not reasons:
                    reasons.append("In library catalog")
                popular_candidates.append(
                    self._format_discovery_book(
                        b,
                        score=pop_score,
                        reasons=reasons,
                        ratings_table=ratings_table,
                        ctx=ctx,
                    )
                )

            popular_books = merge_sort(
                popular_candidates,
                key=lambda item: (
                    -int(item["request_count"]),
                    -(float(item["average_rating"] or 0.0)),
                    -int(item["available_copies"]),
                    item["book_id"],
                ),
            )[:limit]

            return {
                "student_id": ctx["student"]["student_id"],
                "sections": {
                    "recommended_for_you": {
                        "items": rec_payload["recommendations"],
                        "cold_start": rec_payload["cold_start"],
                        "filters_applied": rec_payload["filters_applied"],
                    },
                    "similar_books": {
                        "anchor_book": anchor_book,
                        "items": similar_items,
                    },
                    "explore_categories": {
                        "categories": explore_categories,
                        "count": len(explore_categories),
                    },
                    "recently_added_inventory": {
                        "label": "Recently Added to Library Inventory",
                        "note": "Ordered by library inventory arrival timestamp (created_at), not original publication date.",
                        "items": recently_added,
                    },
                    "discover_something_new": {
                        "items": discover_new,
                    },
                    "popular_books": {
                        "items": popular_books,
                    },
                },
            }
