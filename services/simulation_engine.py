"""
Independent Simulation Engine & Strategy Comparison System for LIBRARY FLOW.

Executes reproducible request scenarios under a controlled integer simulation
clock (`1..duration`) independently for FIFO, PRIORITY, and FAIRNESS policies.

Manually implemented DSA structures used per simulation run:
- SinglyLinkedList: Simulated book inventory.
- HashTable: O(1) book lookup, per-book waiting queues, active pair checks,
  borrowing counters, and per-book allocation counters.
- Queue: FIFO waiting lists.
- PriorityQueue: Priority/Fairness waiting lists (with `rebalance` aging) AND
  the discrete-event priority queue scheduling simulated book return events.
- Stack: Simulated transaction history stack.
- Linear Search: Student lookup.
- Merge Sort: Chronological request ordering and demand/allocation ranking.
"""

from __future__ import annotations

from typing import Any

from dsa import HashTable, PriorityQueue, SinglyLinkedList, Stack, merge_sort
from dsa.searching import linear_search_item
from services.constants import (
    POLICY_FAIRNESS,
    POLICY_FIFO,
    POLICY_PRIORITY,
    TX_ISSUE,
    TX_RETURN,
    TX_WAITLIST,
    VALID_POLICIES,
    ValidationError,
)
from services.waiting_list_service import WaitingListService


def _compute_fairness_metrics(
    accepted_requests: list[dict[str, Any]],
    duration: int,
) -> dict[str, Any]:
    """
    Compute fairness metrics over all accepted requests:
    - Jain's Fairness Index over timeliness score x_i = (duration + 1) - wait_time.
      Strictly positive in (0, 1], equals 1.0 when all requests have equal wait times,
      and penalizes starvation (large waiting-time skew).
    - Per-priority-tier breakdown (requests, served, waiting, avg_wait, max_wait).
    - Long-wait / potential starvation count (wait_time > max(1, duration // 3)).
    """
    if not accepted_requests:
        return {
            "jain_fairness_index": 1.0,
            "wait_by_priority": {},
            "priority_wait_gap": 0.0,
            "long_wait_count": 0,
        }

    timeliness_scores: list[float] = []
    tier_buckets: dict[int, list[dict[str, Any]]] = {}
    long_wait_threshold = max(1, duration // 3)
    long_wait_count = 0

    for req in accepted_requests:
        wait = req["wait_time"]
        capped_wait = min(max(0, wait), duration)
        timeliness_scores.append(float((duration + 1) - capped_wait))
        if wait > long_wait_threshold:
            long_wait_count += 1
        tier = int(req.get("priority", 3))
        tier_buckets.setdefault(tier, []).append(req)

    sum_x = sum(timeliness_scores)
    sum_x_sq = sum(x * x for x in timeliness_scores)
    n = len(timeliness_scores)
    jain = round((sum_x * sum_x) / (n * sum_x_sq), 4) if sum_x_sq > 0 else 1.0

    wait_by_priority: dict[str, dict[str, Any]] = {}
    tier_avgs: list[float] = []
    for tier in sorted(tier_buckets.keys()):
        items = tier_buckets[tier]
        waits = [r["wait_time"] for r in items]
        served_cnt = sum(1 for r in items if r["status"] == "ALLOCATED")
        waiting_cnt = sum(1 for r in items if r["status"] == "WAITING")
        avg_w = round(sum(waits) / len(waits), 4)
        tier_avgs.append(avg_w)
        wait_by_priority[str(tier)] = {
            "priority": tier,
            "requests": len(items),
            "served": served_cnt,
            "waiting": waiting_cnt,
            "avg_wait": avg_w,
            "max_wait": max(waits),
        }

    priority_wait_gap = round(max(tier_avgs) - min(tier_avgs), 4) if tier_avgs else 0.0

    return {
        "jain_fairness_index": jain,
        "wait_by_priority": wait_by_priority,
        "priority_wait_gap": priority_wait_gap,
        "long_wait_count": long_wait_count,
    }


def run_strategy_simulation(
    scenario: dict[str, Any],
    policy: str,
) -> dict[str, Any]:
    """
    Execute an isolated simulation of `scenario` under `policy` without mutating
    `scenario` or affecting any other simulation run or live library state.
    """
    if policy not in VALID_POLICIES:
        raise ValidationError(f"Unsupported simulation policy: {policy}")

    config = dict(scenario.get("config", {}))
    raw_requests = [dict(r) for r in scenario.get("requests", [])]

    parsed_ticks: list[int] = []
    for req in raw_requests:
        raw_tick = req.get("arrival_tick")
        if isinstance(raw_tick, (bool, float)):
            raise ValidationError("Request arrival_tick must be an integer.")
        try:
            tick_val = int(raw_tick)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ValidationError("Request arrival_tick must be an integer.") from exc
        parsed_ticks.append(tick_val)

    duration = int(
        config.get(
            "duration",
            max(parsed_ticks, default=1),
        )
    )
    if duration < 1:
        duration = 1

    for tick_val in parsed_ticks:
        if tick_val < 1 or tick_val > duration:
            raise ValidationError(
                f"Request arrival_tick {tick_val} is outside simulation horizon [1, {duration}]."
            )

    sorted_requests = merge_sort(
        raw_requests,
        key=lambda r: (int(r["arrival_tick"]), int(r.get("req_seq", 0))),
    )

    # Isolated manual DSA structures for this run
    inventory = SinglyLinkedList()
    book_index = HashTable()
    allocation_counts = HashTable()
    total_copies = 0

    for raw_book in scenario.get("books", []):
        book_copy = {
            "book_id": raw_book["book_id"],
            "title": raw_book["title"],
            "author": raw_book.get("author", "Unknown"),
            "category": raw_book.get("category", "General"),
            "total_copies": int(raw_book["total_copies"]),
            "available_copies": int(raw_book["total_copies"]),
            "request_count": 0,
        }
        total_copies += book_copy["total_copies"]
        inventory.append(book_copy)
        book_index.put(book_copy["book_id"], book_copy)
        allocation_counts.put(book_copy["book_id"], 0)

    students = [dict(s) for s in scenario.get("students", [])]
    waiting_lists = WaitingListService(policy=policy)
    return_events = PriorityQueue()  # Min-heap of scheduled returns keyed by return_tick
    tx_stack = Stack()

    active_borrow_counts = HashTable()  # student_id -> int
    active_pairs = HashTable()  # "student_id::book_id" -> True
    for s in students:
        active_borrow_counts.put(s["student_id"], 0)

    timeline: list[dict[str, Any]] = []
    tracked_requests: list[dict[str, Any]] = []
    rejected_requests: list[dict[str, Any]] = []

    req_cursor = 0
    total_incoming = len(sorted_requests)
    currently_borrowed = 0
    total_borrowed_copy_ticks = 0

    def is_eligible(entry: dict[str, Any]) -> bool:
        sid = entry["student_id"]
        bid = entry["book_id"]
        student = linear_search_item(students, sid, key=lambda st: st["student_id"])
        if student is None:
            return False
        if active_pairs.contains(f"{sid}::{bid}"):
            return False
        current_count = active_borrow_counts.get(sid, 0)
        return current_count < int(student["borrowing_limit"])

    # Controlled Simulation Clock: ticks 1 .. duration
    for tick in range(1, duration + 1):
        # 1. Process all scheduled book returns due at `tick`
        while not return_events.is_empty():
            due_tick, _ = return_events.peek_with_priority()
            if due_tick > tick:
                break
            _, ret_evt = return_events.pop_with_priority()
            ret_sid = ret_evt["student_id"]
            ret_bid = ret_evt["book_id"]
            book = book_index.get(ret_bid)
            if book is None:
                continue

            active_pairs.delete(f"{ret_sid}::{ret_bid}")
            active_borrow_counts.put(
                ret_sid, max(0, active_borrow_counts.get(ret_sid, 0) - 1)
            )
            book["available_copies"] += 1
            currently_borrowed = max(0, currently_borrowed - 1)

            reallocated_to: str | None = None
            next_waiter = waiting_lists.pop_next_eligible(
                ret_bid, is_eligible_fn=is_eligible, current_tick=tick
            )
            if next_waiter is not None:
                book["available_copies"] -= 1
                currently_borrowed += 1
                w_sid = next_waiter["student_id"]
                active_pairs.put(f"{w_sid}::{ret_bid}", True)
                active_borrow_counts.put(
                    w_sid, active_borrow_counts.get(w_sid, 0) + 1
                )
                allocation_counts.put(ret_bid, allocation_counts.get(ret_bid, 0) + 1)

                req_ref = next_waiter["request_ref"]
                req_ref["status"] = "ALLOCATED"
                req_ref["allocated_tick"] = tick
                req_ref["wait_time"] = tick - req_ref["arrival_tick"]
                reallocated_to = w_sid

                return_tick = tick + int(next_waiter["borrow_duration"])
                return_events.push(
                    {
                        "student_id": w_sid,
                        "book_id": ret_bid,
                        "req_seq": req_ref["req_seq"],
                    },
                    priority=return_tick,
                )

            tx_entry = {
                "tick": tick,
                "event": TX_RETURN,
                "student_id": ret_sid,
                "book_id": ret_bid,
                "reallocated_to": reallocated_to,
            }
            tx_stack.push(tx_entry)
            timeline.append(tx_entry)

        # 2. Process all requests arriving at `tick`
        while req_cursor < total_incoming and int(sorted_requests[req_cursor]["arrival_tick"]) <= tick:
            raw_req = sorted_requests[req_cursor]
            req_cursor += 1

            sid = raw_req["student_id"]
            bid = raw_req["book_id"]
            req_seq = int(raw_req.get("req_seq", req_cursor))
            borrow_dur = max(1, int(raw_req.get("borrow_duration", 5)))
            arrival_tick = int(raw_req["arrival_tick"])

            student = linear_search_item(students, sid, key=lambda st: st["student_id"])
            book = book_index.get(bid)

            if student is None or book is None:
                rej = {
                    "req_seq": req_seq,
                    "arrival_tick": arrival_tick,
                    "student_id": sid,
                    "book_id": bid,
                    "status": "REJECTED",
                    "reason": "invalid_entity",
                }
                rejected_requests.append(rej)
                continue

            if active_pairs.contains(f"{sid}::{bid}") or waiting_lists.is_waiting(bid, sid):
                rej = {
                    "req_seq": req_seq,
                    "arrival_tick": arrival_tick,
                    "student_id": sid,
                    "book_id": bid,
                    "status": "REJECTED",
                    "reason": "duplicate_active_request",
                }
                rejected_requests.append(rej)
                continue

            if active_borrow_counts.get(sid, 0) >= int(student["borrowing_limit"]):
                rej = {
                    "req_seq": req_seq,
                    "arrival_tick": arrival_tick,
                    "student_id": sid,
                    "book_id": bid,
                    "status": "REJECTED",
                    "reason": "borrowing_limit_reached",
                }
                rejected_requests.append(rej)
                continue

            book["request_count"] += 1
            priority = int(student["priority"])

            if book["available_copies"] > 0:
                book["available_copies"] -= 1
                currently_borrowed += 1
                active_pairs.put(f"{sid}::{bid}", True)
                active_borrow_counts.put(sid, active_borrow_counts.get(sid, 0) + 1)
                allocation_counts.put(bid, allocation_counts.get(bid, 0) + 1)

                req_state = {
                    "req_seq": req_seq,
                    "student_id": sid,
                    "book_id": bid,
                    "priority": priority,
                    "arrival_tick": arrival_tick,
                    "borrow_duration": borrow_dur,
                    "status": "ALLOCATED",
                    "allocated_tick": tick,
                    "wait_time": tick - arrival_tick,
                }
                tracked_requests.append(req_state)
                return_events.push(
                    {"student_id": sid, "book_id": bid, "req_seq": req_seq},
                    priority=tick + borrow_dur,
                )
                tx_entry = {
                    "tick": tick,
                    "event": TX_ISSUE,
                    "student_id": sid,
                    "book_id": bid,
                    "priority": priority,
                }
                tx_stack.push(tx_entry)
                timeline.append(tx_entry)
            else:
                req_state = {
                    "req_seq": req_seq,
                    "student_id": sid,
                    "book_id": bid,
                    "priority": priority,
                    "arrival_tick": arrival_tick,
                    "borrow_duration": borrow_dur,
                    "status": "WAITING",
                    "allocated_tick": None,
                    "wait_time": 0,
                }
                tracked_requests.append(req_state)
                waiting_entry = {
                    "req_seq": req_seq,
                    "book_id": bid,
                    "student_id": sid,
                    "base_priority": priority,
                    "enqueue_tick": arrival_tick,
                    "borrow_duration": borrow_dur,
                    "request_ref": req_state,
                }
                waiting_lists.enqueue(bid, waiting_entry, current_tick=tick)
                tx_entry = {
                    "tick": tick,
                    "event": TX_WAITLIST,
                    "student_id": sid,
                    "book_id": bid,
                    "priority": priority,
                }
                tx_stack.push(tx_entry)
                timeline.append(tx_entry)

        # 3. Accumulate copy-ticks borrowed during this tick
        total_borrowed_copy_ticks += currently_borrowed

    # Finalize wait times for requests still waiting at `duration`
    for req in tracked_requests:
        if req["status"] == "WAITING":
            req["wait_time"] = max(0, duration - req["arrival_tick"])

    served_requests = [r for r in tracked_requests if r["status"] == "ALLOCATED"]
    waiting_requests = [r for r in tracked_requests if r["status"] == "WAITING"]

    all_waits = [r["wait_time"] for r in tracked_requests]
    served_waits = [r["wait_time"] for r in served_requests]
    delayed_served_waits = [w for w in served_waits if w > 0]

    avg_wait = round(sum(all_waits) / len(all_waits), 4) if all_waits else 0.0
    max_wait = max(all_waits) if all_waits else 0
    avg_alloc_delay = (
        round(sum(served_waits) / len(served_waits), 4) if served_waits else 0.0
    )
    avg_waitlisted_delay = (
        round(sum(delayed_served_waits) / len(delayed_served_waits), 4)
        if delayed_served_waits
        else 0.0
    )

    total_capacity_copy_ticks = total_copies * duration
    utilization = (
        round(total_borrowed_copy_ticks / total_capacity_copy_ticks, 4)
        if total_capacity_copy_ticks > 0
        else 0.0
    )

    # Build per-book allocation summary sorted via manual Merge Sort
    book_alloc_rows: list[dict[str, Any]] = []
    for book in inventory.to_list():
        bid = book["book_id"]
        book_alloc_rows.append(
            {
                "book_id": bid,
                "title": book["title"],
                "total_copies": book["total_copies"],
                "request_count": book["request_count"],
                "allocations": allocation_counts.get(bid, 0),
            }
        )
    sorted_book_allocs = merge_sort(
        book_alloc_rows, key=lambda row: row["allocations"], reverse=True
    )
    allocation_by_book = {
        row["book_id"]: row["allocations"] for row in sorted_book_allocs
    }

    fairness_metrics = _compute_fairness_metrics(tracked_requests, duration=duration)

    return {
        "strategy": policy,
        "duration": duration,
        "metrics": {
            "total_requests": len(sorted_requests),
            "accepted_requests": len(tracked_requests),
            "requests_rejected": len(rejected_requests),
            "requests_served": len(served_requests),
            "requests_waiting": len(waiting_requests),
            "average_waiting_time": avg_wait,
            "max_waiting_time": max_wait,
            "average_allocation_delay": avg_alloc_delay,
            "average_waitlisted_delay": avg_waitlisted_delay,
            "book_utilization": utilization,
            "book_utilization_pct": round(utilization * 100, 2),
            "allocation_count_by_book": allocation_by_book,
            "fairness": fairness_metrics,
        },
        "book_breakdown": sorted_book_allocs,
        "timeline": timeline,
        "rejected_requests": rejected_requests,
        "transaction_count": len(tx_stack),
    }


def compare_strategies(
    scenario: dict[str, Any],
    policies: tuple[str, ...] = (POLICY_FIFO, POLICY_PRIORITY, POLICY_FAIRNESS),
) -> dict[str, Any]:
    """
    Run all specified allocation strategies independently on the exact same
    scenario and return a structured multi-strategy comparison report.
    """
    results: dict[str, dict[str, Any]] = {}
    comparison_rows: list[dict[str, Any]] = []

    for policy in policies:
        sim_result = run_strategy_simulation(scenario, policy)
        results[policy] = sim_result
        m = sim_result["metrics"]
        comparison_rows.append(
            {
                "strategy": policy,
                "total_requests": m["total_requests"],
                "accepted_requests": m["accepted_requests"],
                "requests_served": m["requests_served"],
                "requests_waiting": m["requests_waiting"],
                "requests_rejected": m["requests_rejected"],
                "average_waiting_time": m["average_waiting_time"],
                "max_waiting_time": m["max_waiting_time"],
                "average_allocation_delay": m["average_allocation_delay"],
                "book_utilization": m["book_utilization"],
                "book_utilization_pct": m["book_utilization_pct"],
                "jain_fairness_index": m["fairness"]["jain_fairness_index"],
                "priority_wait_gap": m["fairness"]["priority_wait_gap"],
                "long_wait_count": m["fairness"]["long_wait_count"],
                "allocation_count_by_book": m["allocation_count_by_book"],
            }
        )

    summary = {}
    if comparison_rows:
        best_avg_wait = min(comparison_rows, key=lambda r: r["average_waiting_time"])["strategy"]
        lowest_max_wait = min(comparison_rows, key=lambda r: r["max_waiting_time"])["strategy"]
        most_served = max(comparison_rows, key=lambda r: r["requests_served"])["strategy"]
        highest_fairness = max(comparison_rows, key=lambda r: r["jain_fairness_index"])["strategy"]
        summary = {
            "best_avg_wait_strategy": best_avg_wait,
            "lowest_max_wait_strategy": lowest_max_wait,
            "most_served_strategy": most_served,
            "highest_fairness_strategy": highest_fairness,
        }

    total_copies = sum(int(b["total_copies"]) for b in scenario.get("books", []))
    return {
        "scenario_id": scenario.get("scenario_id"),
        "seed": scenario.get("seed"),
        "scenario_config": dict(scenario.get("config", {})),
        "scenario_summary": {
            "num_students": len(scenario.get("students", [])),
            "num_books": len(scenario.get("books", [])),
            "total_copies": total_copies,
            "num_requests": len(scenario.get("requests", [])),
            "duration": int(scenario.get("config", {}).get("duration", 0)),
        },
        "strategies": results,
        "comparison_table": comparison_rows,
        "summary": summary,
    }
