"""
Reproducible Simulation Scenario Generator for LIBRARY FLOW.

Generates deterministic, seed-controlled student rosters, book inventories with
popularity tiers, and request streams across configurable arrival patterns and
demand distributions. Requests are sorted chronologically using manual Merge Sort.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, Optional, Union

from dsa import merge_sort
from services.constants import ValidationError

VALID_ARRIVAL_PATTERNS = ("uniform", "burst", "front_loaded")
VALID_DEMAND_DISTRIBUTIONS = ("skewed", "uniform", "tiered")

_DEPARTMENTS = ("CSE", "ECE", "ME", "CE", "IT", "AI&DS")
_CATEGORIES = ("Algorithms", "Systems", "Databases", "Networks", "AI/ML", "Software Eng")
_SAMPLE_TITLES = (
    "Introduction to Algorithms",
    "Operating System Concepts",
    "Database System Concepts",
    "Computer Networks",
    "Design Patterns",
    "Artificial Intelligence",
    "Compilers: Principles & Tools",
    "Clean Code",
    "Distributed Systems",
    "Computer Architecture",
    "Discrete Mathematics",
    "Machine Learning Basics",
)
_SAMPLE_AUTHORS = (
    "T. Cormen",
    "A. Silberschatz",
    "H. Korth",
    "A. Tanenbaum",
    "E. Gamma",
    "S. Russell",
    "A. Aho",
    "R. Martin",
    "M. Kleppmann",
    "D. Patterson",
    "K. Rosen",
    "T. Mitchell",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_range(
    value: Union[int, tuple[int, int], list[int]],
    field_name: str,
    minimum: int = 1,
) -> tuple[int, int]:
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} cannot be a boolean.")
    if isinstance(value, int):
        if value < minimum:
            raise ValidationError(f"{field_name} must be >= {minimum}.")
        return value, value
    if isinstance(value, (tuple, list)) and len(value) == 2:
        low, high = value
        if (
            not isinstance(low, int)
            or not isinstance(high, int)
            or isinstance(low, bool)
            or isinstance(high, bool)
            or low < minimum
            or high < low
        ):
            raise ValidationError(
                f"{field_name} range must contain integers [{minimum} <= min <= max]."
            )
        return low, high
    raise ValidationError(f"{field_name} must be an integer or a [min, max] pair.")


def _compute_book_weights(num_books: int, distribution: str) -> list[float]:
    if num_books == 0:
        return []
    if distribution == "uniform":
        return [1.0] * num_books
    if distribution == "tiered":
        weights: list[float] = []
        for idx in range(num_books):
            if idx < max(1, num_books // 3):
                weights.append(5.0)
            elif idx < max(2, (2 * num_books) // 3):
                weights.append(2.0)
            else:
                weights.append(1.0)
        return weights
    # "skewed" (Zipf-like demand concentration on top popular books)
    return [round(1.0 / ((rank + 1) ** 1.25), 4) for rank in range(num_books)]


def _sample_arrival_tick(
    rng: random.Random,
    duration: int,
    pattern: str,
    burst_centers: list[int],
) -> int:
    if duration <= 1:
        return 1
    if pattern == "uniform":
        return rng.randint(1, duration)
    if pattern == "front_loaded":
        # Beta-like skew toward earlier ticks so contention develops quickly
        u = rng.random() ** 1.8
        return max(1, min(duration, 1 + int(u * (duration - 1))))
    # "burst": cluster around selected burst centers with small spread
    center = rng.choice(burst_centers)
    spread = max(1, duration // 10)
    tick = center + rng.randint(-spread, spread)
    return max(1, min(duration, tick))


def generate_scenario(
    num_students: int = 12,
    num_books: int = 6,
    copies_per_book: Union[int, tuple[int, int], list[int]] = 2,
    num_requests: int = 40,
    duration: int = 40,
    arrival_pattern: str = "front_loaded",
    demand_distribution: str = "skewed",
    borrow_duration: Union[int, tuple[int, int], list[int]] = (4, 8),
    borrowing_limit: int = 4,
    seed: int = 42,
    scenario_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Generate a reproducible simulation scenario with students, books, and
    chronologically ordered request events.
    """
    if isinstance(num_students, bool) or not isinstance(num_students, int) or num_students < 0:
        raise ValidationError("num_students must be an integer >= 0.")
    if isinstance(num_books, bool) or not isinstance(num_books, int) or num_books < 0:
        raise ValidationError("num_books must be an integer >= 0.")
    if isinstance(num_requests, bool) or not isinstance(num_requests, int) or num_requests < 0:
        raise ValidationError("num_requests must be an integer >= 0.")
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 1:
        raise ValidationError("duration must be an integer >= 1.")
    if isinstance(borrowing_limit, bool) or not isinstance(borrowing_limit, int) or borrowing_limit < 1:
        raise ValidationError("borrowing_limit must be an integer >= 1.")
    if arrival_pattern not in VALID_ARRIVAL_PATTERNS:
        raise ValidationError(
            f"arrival_pattern must be one of {VALID_ARRIVAL_PATTERNS}."
        )
    if demand_distribution not in VALID_DEMAND_DISTRIBUTIONS:
        raise ValidationError(
            f"demand_distribution must be one of {VALID_DEMAND_DISTRIBUTIONS}."
        )

    min_copies, max_copies = _parse_range(copies_per_book, "copies_per_book", minimum=1)
    min_borrow, max_borrow = _parse_range(borrow_duration, "borrow_duration", minimum=1)

    if num_requests > 0 and (num_students == 0 or num_books == 0):
        raise ValidationError(
            "Cannot generate requests when num_students or num_books is 0."
        )

    rng = random.Random(seed)

    # 1. Generate Students with realistic priorities (1=High, 2=Medium, 3=Standard)
    students: list[dict[str, Any]] = []
    priority_choices = [1, 2, 3]
    priority_weights = [0.20, 0.35, 0.45]
    for i in range(1, num_students + 1):
        priority = rng.choices(priority_choices, weights=priority_weights, k=1)[0]
        students.append(
            {
                "student_id": f"SIM-S{i:03d}",
                "name": f"Student {i:03d}",
                "department": _DEPARTMENTS[(i - 1) % len(_DEPARTMENTS)],
                "borrowing_limit": borrowing_limit,
                "priority": priority,
            }
        )

    # 2. Generate Books with popularity weights
    book_weights = _compute_book_weights(num_books, demand_distribution)
    books: list[dict[str, Any]] = []
    for i in range(1, num_books + 1):
        copies = rng.randint(min_copies, max_copies)
        base_title = _SAMPLE_TITLES[(i - 1) % len(_SAMPLE_TITLES)]
        title = base_title if i <= len(_SAMPLE_TITLES) else f"{base_title} (Vol. {i})"
        books.append(
            {
                "book_id": f"SIM-B{i:03d}",
                "title": title,
                "author": _SAMPLE_AUTHORS[(i - 1) % len(_SAMPLE_AUTHORS)],
                "category": _CATEGORIES[(i - 1) % len(_CATEGORIES)],
                "total_copies": copies,
                "available_copies": copies,
                "request_count": 0,
                "demand_weight": book_weights[i - 1],
            }
        )

    # 3. Generate Reproducible Request Stream
    burst_centers = [
        max(1, duration // 5),
        max(1, duration // 2),
        max(1, (4 * duration) // 5),
    ]

    raw_requests: list[dict[str, Any]] = []
    for seq in range(1, num_requests + 1):
        arrival_tick = _sample_arrival_tick(rng, duration, arrival_pattern, burst_centers)
        student = rng.choice(students)
        book = rng.choices(books, weights=book_weights, k=1)[0]
        hold_ticks = rng.randint(min_borrow, max_borrow)

        raw_requests.append(
            {
                "req_seq": seq,
                "arrival_tick": arrival_tick,
                "student_id": student["student_id"],
                "book_id": book["book_id"],
                "borrow_duration": hold_ticks,
                "priority": student["priority"],
            }
        )

    # Sort requests chronologically using manual Merge Sort (tie-broken by req_seq)
    sorted_requests = merge_sort(
        raw_requests, key=lambda r: (r["arrival_tick"], r["req_seq"])
    )
    # Re-index req_seq cleanly in chronological order
    for idx, req in enumerate(sorted_requests, start=1):
        req["req_seq"] = idx

    return {
        "scenario_id": scenario_id or f"SCN-{seed}-{num_requests}",
        "created_at": _utc_now(),
        "seed": seed,
        "config": {
            "num_students": num_students,
            "num_books": num_books,
            "copies_per_book": (
                min_copies if min_copies == max_copies else [min_copies, max_copies]
            ),
            "num_requests": num_requests,
            "duration": duration,
            "arrival_pattern": arrival_pattern,
            "demand_distribution": demand_distribution,
            "borrow_duration": (
                min_borrow if min_borrow == max_borrow else [min_borrow, max_borrow]
            ),
            "borrowing_limit": borrowing_limit,
            "seed": seed,
        },
        "books": books,
        "students": students,
        "requests": sorted_requests,
    }
