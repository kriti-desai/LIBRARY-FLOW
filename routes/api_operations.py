"""
REST API routes for Book Requests, Returns, Waiting Lists, Allocation Policy,
Transaction History & Undo, and Dashboard Analytics.
"""

from __future__ import annotations

from flask import Blueprint, request

from dsa.searching import linear_search_item
from routes.helpers import get_analytics, get_library, parse_json_body, success_response
from services.constants import STATUS_WAITING, NotFoundError, ValidationError

operations_bp = Blueprint("api_operations", __name__, url_prefix="/api")


def _enrich_request(lib, req: dict) -> dict:
    book_title = req["book_id"]
    student_name = req["student_id"]
    try:
        book_title = lib.get_book(req["book_id"])["title"]
    except Exception:
        pass
    try:
        student_name = lib.get_student(req["student_id"])["name"]
    except Exception:
        pass
    waiting_pos = (
        lib.get_waiting_position(req["book_id"], req["student_id"])
        if req["status"] == STATUS_WAITING
        else None
    )
    return {
        **req,
        "book_title": book_title,
        "student_name": student_name,
        "waiting_position": waiting_pos if waiting_pos != -1 else None,
    }


# ------------------------------------------------------------------
# Book Requests
# ------------------------------------------------------------------
@operations_bp.post("/requests")
def submit_request():
    lib = get_library()
    body = parse_json_body()
    student_id = str(body.get("student_id", "")).strip()
    book_id = str(body.get("book_id", "")).strip()
    if not student_id or not book_id:
        raise ValidationError("Both 'student_id' and 'book_id' are required.")
    with lib.state_lock:
        result = lib.request_book(student_id=student_id, book_id=book_id)
        result["request"] = _enrich_request(lib, result["request"])
    msg = (
        "Book allocated immediately."
        if result["status"] == "ALLOCATED"
        else f"No copies available; added to waiting list at position #{result['waiting_position']}."
    )
    return success_response(result, status_code=201, message=msg)


@operations_bp.get("/requests")
def list_requests():
    lib = get_library()
    status = request.args.get("status") or None
    student_id = request.args.get("student_id") or None
    book_id = request.args.get("book_id") or None
    with lib.state_lock:
        raw_requests = lib.get_requests(status=status, student_id=student_id, book_id=book_id)
        enriched = [_enrich_request(lib, r) for r in reversed(raw_requests)]
    return success_response({"requests": enriched, "count": len(enriched)})


@operations_bp.get("/requests/<request_id>")
def get_request_status(request_id: str):
    lib = get_library()
    with lib.state_lock:
        found = linear_search_item(
            lib.requests, request_id.strip(), key=lambda r: r["request_id"]
        )
        if found is None:
            raise NotFoundError(f"Request '{request_id}' not found.")
        enriched = _enrich_request(lib, found)
    return success_response({"request": enriched})


# ------------------------------------------------------------------
# Book Returns
# ------------------------------------------------------------------
@operations_bp.post("/returns")
def return_book():
    lib = get_library()
    body = parse_json_body()
    student_id = str(body.get("student_id", "")).strip()
    book_id = str(body.get("book_id", "")).strip()
    if not student_id or not book_id:
        raise ValidationError("Both 'student_id' and 'book_id' are required.")
    result = lib.return_book(student_id=student_id, book_id=book_id)
    msg = "Book returned successfully."
    if result.get("reallocated_to"):
        msg += f" Reallocated automatically to {result['reallocated_to']['student_id']}."
    return success_response(result, message=msg)


# ------------------------------------------------------------------
# Waiting Lists & Allocation Policy
# ------------------------------------------------------------------
@operations_bp.get("/waiting-lists")
def get_all_waiting_lists():
    lib = get_library()
    with lib.state_lock:
        policy = lib.get_policy()
        all_lists = lib.get_all_waiting_lists()
        items = []
        for book_id, entries in all_lists.items():
            try:
                book = lib.get_book(book_id)
                book_title = book["title"]
            except Exception:
                book_title = book_id
            for entry in entries:
                items.append({**entry, "book_title": book_title})
    return success_response(
        {
            "policy": policy,
            "waiting_lists": all_lists,
            "entries": items,
            "count": len(items),
        }
    )


@operations_bp.get("/waiting-lists/<book_id>")
def get_book_waiting_list(book_id: str):
    lib = get_library()
    with lib.state_lock:
        policy = lib.get_policy()
        book = lib.get_book(book_id)
        entries = lib.get_waiting_list(book_id)
        enriched = [{**e, "book_title": book["title"]} for e in entries]
    return success_response(
        {
            "policy": policy,
            "book": book,
            "entries": enriched,
            "count": len(enriched),
        }
    )


@operations_bp.get("/policy")
def get_policy():
    lib = get_library()
    return success_response({"policy": lib.get_policy()})


@operations_bp.put("/policy")
def set_policy():
    lib = get_library()
    body = parse_json_body()
    policy = str(body.get("policy", "")).strip().upper()
    updated = lib.set_policy(policy)
    return success_response({"policy": updated}, message=f"Allocation policy set to {updated}.")


# ------------------------------------------------------------------
# Transaction History & Undo Stack
# ------------------------------------------------------------------
@operations_bp.get("/transactions")
def get_transactions():
    lib = get_library()
    with lib.state_lock:
        txs = lib.get_transactions(newest_first=True)
        undo_stack = lib.get_undo_stack_items()
    return success_response(
        {
            "transactions": txs,
            "count": len(txs),
            "undo_available": len(undo_stack) > 0,
            "undo_stack_size": len(undo_stack),
            "next_undo": undo_stack[0] if undo_stack else None,
        }
    )


@operations_bp.post("/transactions/undo")
def undo_transaction():
    lib = get_library()
    result = lib.undo_last_transaction()
    return success_response(
        result,
        message=f"Undid {result['undone_transaction']['type']} ({result['undone_transaction']['tx_id']}).",
    )


# ------------------------------------------------------------------
# Dashboard Analytics & Demo Dataset Controls
# ------------------------------------------------------------------
@operations_bp.get("/dashboard")
def get_dashboard():
    analytics = get_analytics()
    data = analytics.get_dashboard_analytics()
    return success_response(data)


@operations_bp.post("/system/seed-demo")
def seed_demo_data():
    """Populate realistic sample books, students, and initial requests when empty or requested."""
    lib = get_library()
    with lib.state_lock:
        if lib.list_books() or lib.list_students():
            return success_response(
                {"seeded": False},
                message="Library already contains records. Reset first to reload demo data.",
            )

        demo_books = [
            ("B101", "Introduction to Algorithms", "Thomas H. Cormen", "Algorithms", 2),
            ("B102", "Operating System Concepts", "Abraham Silberschatz", "Systems", 2),
            ("B103", "Database System Concepts", "Henry F. Korth", "Databases", 3),
            ("B104", "Computer Networking", "James F. Kurose", "Networks", 2),
            ("B105", "Design Patterns", "Erich Gamma", "Software Eng", 1),
            ("B106", "Artificial Intelligence: A Modern Approach", "Stuart Russell", "AI/ML", 2),
        ]
        for bid, title, author, cat, copies in demo_books:
            lib.add_book(bid, title, author, cat, copies)

        demo_students = [
            ("S201", "Aarav Sharma", "CSE", 3, 2),
            ("S202", "Diya Patel", "CSE", 3, 1),
            ("S203", "Kabir Nair", "ECE", 3, 3),
            ("S204", "Meera Iyer", "AI&DS", 4, 1),
            ("S205", "Rohan Verma", "IT", 3, 3),
            ("S206", "Ananya Rao", "CSE", 2, 2),
        ]
        for sid, name, dept, limit, prio in demo_students:
            lib.register_student(sid, name, dept, borrowing_limit=limit, priority=prio)

        # Create sample demand, active loans, and waiting queue entries
        lib.request_book("S201", "B101")
        lib.request_book("S202", "B101")
        lib.request_book("S203", "B101")  # waitlisted
        lib.request_book("S204", "B101")  # waitlisted
        lib.request_book("S201", "B105")
        lib.request_book("S205", "B105")  # waitlisted
        lib.request_book("S206", "B102")
        lib.request_book("S202", "B103")
        lib.request_book("S204", "B106")

    return success_response({"seeded": True}, message="Demo library dataset loaded.")


@operations_bp.post("/system/reset")
def reset_system_data():
    lib = get_library()
    lib.reset_all()
    return success_response({"reset": True}, message="All library data has been reset.")
