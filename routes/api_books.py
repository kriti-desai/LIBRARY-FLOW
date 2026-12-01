"""REST API routes for Book Inventory Management."""

from __future__ import annotations

from flask import Blueprint, request

from routes.helpers import (
    get_library,
    parse_int_field,
    parse_json_body,
    success_response,
)

books_bp = Blueprint("api_books", __name__, url_prefix="/api/books")


@books_bp.get("")
def list_books():
    lib = get_library()
    sort_by = request.args.get("sort_by", "book_id")
    reverse = request.args.get("reverse", "false").lower() == "true"
    algorithm = request.args.get("algorithm", "merge")
    if algorithm not in ("merge", "bubble"):
        algorithm = "merge"
    books = lib.list_books(sort_by=sort_by, reverse=reverse, algorithm=algorithm)
    return success_response({"books": books, "count": len(books), "sort_algorithm": algorithm})


@books_bp.post("")
def add_book():
    lib = get_library()
    body = parse_json_body()
    total_copies = parse_int_field(body, "total_copies", required=True)
    book = lib.add_book(
        book_id=body.get("book_id", ""),
        title=body.get("title", ""),
        author=body.get("author", ""),
        category=body.get("category", "General"),
        total_copies=total_copies,
    )
    return success_response({"book": book}, status_code=201, message="Book added successfully.")


@books_bp.put("/<book_id>")
def update_book(book_id: str):
    lib = get_library()
    body = parse_json_body()
    total_copies = (
        parse_int_field(body, "total_copies", required=False)
        if "total_copies" in body
        else None
    )
    book = lib.update_book(
        book_id=book_id,
        title=body.get("title"),
        author=body.get("author"),
        category=body.get("category"),
        total_copies=total_copies,
    )
    return success_response({"book": book}, message="Book updated successfully.")


@books_bp.delete("/<book_id>")
def delete_book(book_id: str):
    lib = get_library()
    removed = lib.delete_book(book_id)
    return success_response({"deleted": removed}, message="Book deleted successfully.")


@books_bp.get("/search")
def search_books():
    lib = get_library()
    query = request.args.get("q", "")
    mode = request.args.get("mode", "keyword")
    if mode == "binary" and query.strip():
        found = lib.search_book_binary(query.strip())
        results = [found] if found is not None else []
        return success_response({"books": results, "count": len(results), "search_mode": "binary_search"})
    results = lib.search_books(query)
    return success_response({"books": results, "count": len(results), "search_mode": "keyword"})


@books_bp.get("/demand")
def books_by_demand():
    lib = get_library()
    books = lib.get_books_by_demand()
    return success_response({"books": books, "count": len(books), "sort_algorithm": "merge_sort"})
