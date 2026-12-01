"""Flask blueprint serving the 8 HTML application pages."""

from __future__ import annotations

from flask import Blueprint, render_template

pages_bp = Blueprint("pages", __name__)


@pages_bp.get("/")
def dashboard_page():
    return render_template("dashboard.html", active_page="dashboard")


@pages_bp.get("/books")
def books_page():
    return render_template("books.html", active_page="books")


@pages_bp.get("/students")
def students_page():
    return render_template("students.html", active_page="students")


@pages_bp.get("/requests")
def requests_page():
    return render_template("requests.html", active_page="requests")


@pages_bp.get("/waiting-queue")
def waiting_queue_page():
    return render_template("waiting_queue.html", active_page="waiting_queue")


@pages_bp.get("/simulation")
def simulation_page():
    return render_template("simulation.html", active_page="simulation")


@pages_bp.get("/comparison")
def comparison_page():
    return render_template("comparison.html", active_page="comparison")


@pages_bp.get("/transactions")
def transactions_page():
    return render_template("transactions.html", active_page="transactions")
