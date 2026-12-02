"""
Learning Path Engine Service (Phase 4).

Organizes library books for any subject or topic into progressive difficulty
stages (`Beginner`, `Intermediate`, `Advanced`, `Expert`) while classifying
ambiguous/unannotated titles honestly as `Unspecified`. Tracks student
reading progress using existing borrowing, return, and request records without
exposing any other student's history.
"""

from __future__ import annotations

import re
from typing import Any

from dsa import HashTable, merge_sort
from services.book_service import _has_disallowed_control_chars
from services.constants import (
    DIFFICULTY_ADVANCED,
    DIFFICULTY_BEGINNER,
    DIFFICULTY_EXPERT,
    DIFFICULTY_INTERMEDIATE,
    MAX_SEARCH_QUERY_LENGTH,
    STATUS_ALLOCATED,
    STATUS_RETURNED,
    STATUS_WAITING,
    TX_RETURN,
    VALID_DIFFICULTY_LEVELS,
    ValidationError,
)
from services.library_service import LibraryService
from services.recommendation_service import (
    _normalize_category,
    _related_categories_for,
    _tokenize,
)


DIFFICULTY_UNSPECIFIED = "Unspecified"
LEARNING_PATH_STAGE_ORDER = (
    DIFFICULTY_BEGINNER,
    DIFFICULTY_INTERMEDIATE,
    DIFFICULTY_ADVANCED,
    DIFFICULTY_EXPERT,
    DIFFICULTY_UNSPECIFIED,
)

READING_STATUS_NOT_STARTED = "NOT_STARTED"
READING_STATUS_CURRENTLY_BORROWED = "CURRENTLY_BORROWED"
READING_STATUS_COMPLETED_RETURNED = "COMPLETED_RETURNED"

# Conservative multi-subject topic aliases to support short queries (e.g., OS, AI, DSA)
_TOPIC_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "os": ("operating system", "operating systems", "systems", "kernel"),
    "operating systems": ("operating system", "systems", "kernel", "virtual memory"),
    "operating system": ("operating systems", "systems", "kernel"),
    "ai": ("artificial intelligence", "ai/ml", "machine learning"),
    "artificial intelligence": ("ai", "ai/ml", "machine learning", "intelligent"),
    "ml": ("machine learning", "ai/ml", "artificial intelligence"),
    "dsa": ("algorithms", "data structures"),
    "data structures": ("algorithms", "dsa", "trees", "graphs"),
    "python": ("python", "programming", "scripting"),
    "python programming": ("python", "programming"),
    "economics": ("economics", "economy", "markets", "macroeconomics", "microeconomics"),
    "business management": ("business", "management", "strategy", "leadership"),
    "finance": ("finance", "economics", "investment", "markets"),
    "literature": ("literature", "novels", "fiction", "classics"),
    "math": ("mathematics", "algebra", "calculus", "linear algebra"),
    "mathematics": ("mathematics", "math", "algebra", "calculus", "proofs"),
}

# Conservative lexical cues checked strictly when explicit difficulty is missing
_CONSERVATIVE_CLUE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    DIFFICULTY_BEGINNER: (
        re.compile(r"\bbeginner\b", re.IGNORECASE),
        re.compile(r"\bbeginners\b", re.IGNORECASE),
        re.compile(r"\bfor beginners\b", re.IGNORECASE),
        re.compile(r"\bintroduction to\b", re.IGNORECASE),
        re.compile(r"\bintroductory\b", re.IGNORECASE),
        re.compile(r"\bbasics\b", re.IGNORECASE),
        re.compile(r"\bfundamentals\b", re.IGNORECASE),
        re.compile(r"\bfoundations\b", re.IGNORECASE),
        re.compile(r"\bprimer\b", re.IGNORECASE),
        re.compile(r"\bgetting started\b", re.IGNORECASE),
        re.compile(r"\b101\b", re.IGNORECASE),
        re.compile(r"\bfirst course\b", re.IGNORECASE),
        re.compile(r"\bconcepts\b", re.IGNORECASE),
        re.compile(r"\ba short history\b", re.IGNORECASE),
        re.compile(r"\bbrief history\b", re.IGNORECASE),
    ),
    DIFFICULTY_INTERMEDIATE: (
        re.compile(r"\bintermediate\b", re.IGNORECASE),
        re.compile(r"\bapplied\b", re.IGNORECASE),
        re.compile(r"\bpractical\b", re.IGNORECASE),
        re.compile(r"\bdesign patterns\b", re.IGNORECASE),
        re.compile(r"\bclean architecture\b", re.IGNORECASE),
        re.compile(r"\bmodern approach\b", re.IGNORECASE),
        re.compile(r"\bhands-on\b", re.IGNORECASE),
        re.compile(r"\bin practice\b", re.IGNORECASE),
    ),
    DIFFICULTY_ADVANCED: (
        re.compile(r"\badvanced\b", re.IGNORECASE),
        re.compile(r"\bgraduate\b", re.IGNORECASE),
        re.compile(r"\binternals\b", re.IGNORECASE),
        re.compile(r"\bdeep dive\b", re.IGNORECASE),
        re.compile(r"\bformal methods\b", re.IGNORECASE),
        re.compile(r"\badvanced theory\b", re.IGNORECASE),
    ),
    DIFFICULTY_EXPERT: (
        re.compile(r"\bexpert\b", re.IGNORECASE),
        re.compile(r"\bresearch[-\s]+level\b", re.IGNORECASE),
        re.compile(r"\bdoctoral\b", re.IGNORECASE),
        re.compile(r"\bcutting[-\s]+edge\b", re.IGNORECASE),
        re.compile(r"\bcomprehensive reference\b", re.IGNORECASE),
    ),
}

_RAW_QUERY_TOKEN_RE = re.compile(r"[a-z0-9+#]+")


def validate_learning_topic(topic: Any) -> str:
    """Validate and sanitize a requested learning-path subject or topic."""
    if not isinstance(topic, str):
        raise ValidationError("Learning path topic must be a string.")
    if _has_disallowed_control_chars(topic):
        raise ValidationError("Learning path topic contains invalid control characters.")
    cleaned = " ".join(topic.strip().split())
    if not cleaned:
        raise ValidationError("Learning path topic is required.")
    if len(cleaned) > MAX_SEARCH_QUERY_LENGTH:
        raise ValidationError(
            f"Learning path topic cannot exceed {MAX_SEARCH_QUERY_LENGTH} characters."
        )
    if not any(ch.isalnum() for ch in cleaned):
        raise ValidationError("Learning path topic must include alphanumeric keywords.")
    return cleaned


def classify_book_difficulty(book: dict[str, Any]) -> tuple[str, str]:
    """
    Determine effective difficulty strictly using:
      1. Explicit book difficulty metadata.
      2. Unambiguous conservative title/tag/description clues when absent.
      3. 'Unspecified' when reliable evidence is lacking.
    """
    explicit = book.get("difficulty")
    if isinstance(explicit, str) and explicit in VALID_DIFFICULTY_LEVELS:
        return explicit, "explicit_metadata"

    cue_text = " ".join(
        [
            book.get("title", ""),
            " ".join(str(t) for t in (book.get("tags") or [])),
            book.get("description", ""),
        ]
    )
    matched_levels: list[str] = []
    for level in VALID_DIFFICULTY_LEVELS:
        patterns = _CONSERVATIVE_CLUE_PATTERNS.get(level, ())
        if any(pat.search(cue_text) for pat in patterns):
            matched_levels.append(level)

    if len(matched_levels) == 1:
        return matched_levels[0], "conservative_clue"

    return DIFFICULTY_UNSPECIFIED, "unspecified"


class LearningPathService:
    """
    Generates ordered multi-subject learning progressions and tracks individual
    student borrowing completion safely using manual HashTable and merge_sort.
    """

    def __init__(self, library_service: LibraryService) -> None:
        self.library = library_service

    def _build_student_reading_tables(self, student_id: str) -> dict[str, HashTable]:
        """Build O(1) HashTable lookup sets strictly for one student's borrowing records."""
        return self.library.collect_student_reading_tables(student_id)

    def _score_topic_match(self, book: dict[str, Any], topic: str) -> tuple[float, list[str]]:
        """Score how well a book matches a requested subject/topic across metadata fields."""
        topic_low = topic.lower()
        topic_tokens = set(_tokenize(topic_low))
        if not topic_tokens:
            # Handle 1-character or special topics like 'C' or 'OS'
            topic_tokens = {
                tok for tok in _RAW_QUERY_TOKEN_RE.findall(topic_low) if tok
            }

        expanded_phrases = list(_TOPIC_EXPANSIONS.get(topic_low, ()))
        for tok in list(topic_tokens):
            for phrase in _TOPIC_EXPANSIONS.get(tok, ()):
                if phrase not in expanded_phrases:
                    expanded_phrases.append(phrase)

        title = book.get("title", "")
        author = book.get("author", "")
        category = book.get("category", "")
        description = book.get("description", "")
        tags = [str(t) for t in (book.get("tags") or [])]

        title_low = title.lower()
        author_low = author.lower()
        cat_low = _normalize_category(category)
        desc_low = description.lower()
        tags_low = [t.lower() for t in tags]

        title_toks = set(_RAW_QUERY_TOKEN_RE.findall(title_low))
        author_toks = set(_RAW_QUERY_TOKEN_RE.findall(author_low))
        cat_toks = set(_RAW_QUERY_TOKEN_RE.findall(cat_low))
        desc_toks = set(_RAW_QUERY_TOKEN_RE.findall(desc_low))
        tag_toks = set()
        for t in tags_low:
            tag_toks.update(_RAW_QUERY_TOKEN_RE.findall(t))

        score = 0.0
        matched_fields: list[str] = []

        # Direct phrase & token matching across primary fields
        if re.search(rf"\b{re.escape(topic_low)}\b", cat_low) or topic_low == cat_low:
            score += 4.5
            matched_fields.append("category")
        elif topic_tokens and (topic_tokens & cat_toks):
            overlap = len(topic_tokens & cat_toks) / len(topic_tokens)
            score += 3.5 * overlap
            matched_fields.append("category")

        if any(re.search(rf"\b{re.escape(topic_low)}\b", t) or topic_low == t for t in tags_low):
            score += 4.2
            matched_fields.append("tags")
        elif topic_tokens and (topic_tokens & tag_toks):
            overlap = len(topic_tokens & tag_toks) / len(topic_tokens)
            score += 3.2 * overlap
            matched_fields.append("tags")

        if re.search(rf"\b{re.escape(topic_low)}\b", title_low):
            score += 4.0
            matched_fields.append("title")
        elif topic_tokens and (topic_tokens & title_toks):
            overlap = len(topic_tokens & title_toks) / len(topic_tokens)
            score += 3.0 * overlap
            matched_fields.append("title")

        if desc_low and re.search(rf"\b{re.escape(topic_low)}\b", desc_low):
            score += 2.6
            matched_fields.append("description")
        elif topic_tokens and (topic_tokens & desc_toks):
            overlap = len(topic_tokens & desc_toks) / len(topic_tokens)
            score += 2.0 * overlap
            matched_fields.append("description")

        if author_low and (re.search(rf"\b{re.escape(topic_low)}\b", author_low) or (topic_tokens & author_toks)):
            score += 1.5
            matched_fields.append("author")

        # Conservative topic expansion / related-category matching
        if score == 0.0 and expanded_phrases:
            combined_text = " ".join([title_low, cat_low, " ".join(tags_low), desc_low])
            for alias in expanded_phrases:
                if alias == cat_low or re.search(rf"\b{re.escape(alias)}\b", cat_low):
                    score += 2.4
                    matched_fields.append("related category/subject")
                    break
                if re.search(rf"\b{re.escape(alias)}\b", combined_text):
                    score += 2.0
                    matched_fields.append("related subject terms")
                    break

        if score == 0.0 and cat_low and topic_low in _related_categories_for(cat_low):
            score += 1.4
            matched_fields.append("related category")

        if score <= 0.0:
            return 0.0, []

        dedup_fields: list[str] = []
        for f in matched_fields:
            if f not in dedup_fields:
                dedup_fields.append(f)

        reasons = [f"Matches '{topic}' in {', '.join(dedup_fields)}"]
        return round(score, 3), reasons

    def _compute_progress_summary(self, ordered_items: list[dict[str, Any]]) -> dict[str, Any]:
        total = len(ordered_items)
        not_started = 0
        currently_borrowed = 0
        completed_returned = 0
        waitlisted = 0

        for item in ordered_items:
            status = item["reading_status"]
            if status == READING_STATUS_CURRENTLY_BORROWED:
                currently_borrowed += 1
            elif status == READING_STATUS_COMPLETED_RETURNED:
                completed_returned += 1
            else:
                not_started += 1
            if item["is_waitlisted"]:
                waitlisted += 1

        pct = round((completed_returned / total) * 100.0, 1) if total > 0 else 0.0
        return {
            "total_relevant_books": total,
            "not_started_count": not_started,
            "currently_borrowed_count": currently_borrowed,
            "completed_returned_count": completed_returned,
            "waitlisted_count": waitlisted,
            "completion_percentage": pct,
            "progress_note": (
                "Progress reflects books borrowed and returned in this library; "
                "returning a book marks reading progress rather than formal subject mastery."
            ),
        }

    # ------------------------------------------------------------------
    # Public APIs
    # ------------------------------------------------------------------
    def generate_learning_path(
        self,
        student_id: str,
        topic: Any,
    ) -> dict[str, Any]:
        """Generate a progressive, deterministic learning path for the authenticated student."""
        clean_topic = validate_learning_topic(topic)

        with self.library.state_lock:
            student = self.library.students.get_student(str(student_id).strip())
            sid = student["student_id"]
            reading = self._build_student_reading_tables(sid)
            all_books = self.library.books.list_books(sort_by="book_id", algorithm="merge")

            buckets: dict[str, list[dict[str, Any]]] = {
                level: [] for level in LEARNING_PATH_STAGE_ORDER
            }
            used_clue_inference = False
            has_unspecified = False

            for book in all_books:
                relevance, reasons = self._score_topic_match(book, clean_topic)
                if relevance <= 0.0:
                    continue

                effective_diff, diff_source = classify_book_difficulty(book)
                if diff_source == "conservative_clue":
                    used_clue_inference = True
                    reasons.append(
                        f"Difficulty '{effective_diff}' inferred conservatively from title/tags/description"
                    )
                elif diff_source == "explicit_metadata":
                    reasons.append(f"Explicit difficulty level: {effective_diff}")
                else:
                    has_unspecified = True
                    reasons.append(
                        "Difficulty metadata is not specified for this title"
                    )

                bid = book["book_id"]
                if reading["active_ids"].contains(bid):
                    reading_status = READING_STATUS_CURRENTLY_BORROWED
                elif reading["returned_ids"].contains(bid):
                    reading_status = READING_STATUS_COMPLETED_RETURNED
                else:
                    reading_status = READING_STATUS_NOT_STARTED

                avail_copies = int(book.get("available_copies") or 0)
                total_copies = int(book.get("total_copies") or 0)
                is_available = avail_copies > 0
                avail_label = (
                    f"Available ({avail_copies} of {total_copies} copies)"
                    if is_available
                    else f"Currently Unavailable (0 of {total_copies} copies)"
                )

                entry: dict[str, Any] = {
                    "book_id": bid,
                    "title": book["title"],
                    "author": book["author"],
                    "category": book["category"],
                    "difficulty": book.get("difficulty"),
                    "effective_difficulty": effective_diff,
                    "difficulty_source": diff_source,
                    "description": book.get("description", ""),
                    "tags": list(book.get("tags") or []),
                    "published_year": book.get("published_year"),
                    "total_copies": total_copies,
                    "available_copies": avail_copies,
                    "is_available": is_available,
                    "availability_label": avail_label,
                    "reading_status": reading_status,
                    "is_waitlisted": reading["waitlisted_ids"].contains(bid),
                    "relevance_score": relevance,
                    "reasons": reasons,
                }
                buckets[effective_diff].append(entry)

            # Deterministic sorting within every stage via manual merge_sort
            for level in LEARNING_PATH_STAGE_ORDER:
                buckets[level] = merge_sort(
                    buckets[level],
                    key=lambda item: (
                        -float(item["relevance_score"]),
                        0 if item["is_available"] else 1,
                        -int(item["available_copies"]),
                        item["book_id"],
                    ),
                )

            recommended_order: list[dict[str, Any]] = []
            step_counter = 1
            for level in LEARNING_PATH_STAGE_ORDER:
                for item in buckets[level]:
                    item["step_number"] = step_counter
                    recommended_order.append(item)
                    step_counter += 1

            progress = self._compute_progress_summary(recommended_order)

            limitations: list[str] = []
            if not recommended_order:
                limitations.append(
                    f"No books in the current library inventory matched '{clean_topic}'."
                )
            if used_clue_inference:
                limitations.append(
                    "Some matched books lack explicit difficulty metadata and were grouped using conservative title/tag/description cues."
                )
            if has_unspecified:
                limitations.append(
                    "Some matched books have no reliable difficulty metadata or clear level cues and are listed under 'Unspecified'."
                )

            return {
                "student_id": sid,
                "topic": clean_topic,
                "total_relevant_books": len(recommended_order),
                "levels": {
                    level: list(buckets[level]) for level in LEARNING_PATH_STAGE_ORDER
                },
                "beginner_books": list(buckets[DIFFICULTY_BEGINNER]),
                "intermediate_books": list(buckets[DIFFICULTY_INTERMEDIATE]),
                "advanced_books": list(buckets[DIFFICULTY_ADVANCED]),
                "expert_books": list(buckets[DIFFICULTY_EXPERT]),
                "unspecified_books": list(buckets[DIFFICULTY_UNSPECIFIED]),
                "recommended_order": recommended_order,
                "progress": progress,
                "limitations": limitations,
            }

    def get_learning_path_progress(
        self,
        student_id: str,
        topic: Any,
    ) -> dict[str, Any]:
        """Return strictly the authenticated student's reading progress on a topic learning path."""
        path_data = self.generate_learning_path(student_id=student_id, topic=topic)
        items_progress = [
            {
                "step_number": item["step_number"],
                "book_id": item["book_id"],
                "title": item["title"],
                "effective_difficulty": item["effective_difficulty"],
                "reading_status": item["reading_status"],
                "is_waitlisted": item["is_waitlisted"],
                "available_copies": item["available_copies"],
                "is_available": item["is_available"],
            }
            for item in path_data["recommended_order"]
        ]
        return {
            "student_id": path_data["student_id"],
            "topic": path_data["topic"],
            "total_relevant_books": path_data["total_relevant_books"],
            "progress": path_data["progress"],
            "items": items_progress,
        }
