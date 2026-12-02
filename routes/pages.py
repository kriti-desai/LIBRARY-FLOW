"""Flask blueprint serving the 8 HTML application pages."""

from __future__ import annotations

from flask import Blueprint, redirect, render_template, url_for

from routes.helpers import admin_required, get_current_user
from services.constants import ROLE_STUDENT

pages_bp = Blueprint("pages", __name__)


@pages_bp.get("/")
def dashboard_page():
    user = get_current_user()
    if user is None:
        return redirect(url_for("auth.login_page"))
    if user.get("role") == ROLE_STUDENT:
        return redirect(url_for("auth.student_dashboard_page"))
    return render_template("dashboard.html", active_page="dashboard")


@pages_bp.get("/books")
@admin_required
def books_page():
    return render_template("books.html", active_page="books")


@pages_bp.get("/scan")
@admin_required
def scan_page():
    return render_template("scan.html", active_page="scan")


@pages_bp.get("/students")
@admin_required
def students_page():
    return render_template("students.html", active_page="students")


@pages_bp.get("/requests")
@admin_required
def requests_page():
    return render_template("requests.html", active_page="requests")


@pages_bp.get("/waiting-queue")
@admin_required
def waiting_queue_page():
    return render_template("waiting_queue.html", active_page="waiting_queue")


@pages_bp.get("/due-dates")
@admin_required
def due_dates_page():
    return render_template("due_dates.html", active_page="due_dates")


@pages_bp.get("/notifications")
@admin_required
def notifications_page():
    return render_template("notifications.html", active_page="notifications")


@pages_bp.get("/simulation")
@admin_required
def simulation_page():
    return render_template("simulation.html", active_page="simulation")


@pages_bp.get("/comparison")
@admin_required
def comparison_page():
    return render_template("comparison.html", active_page="comparison")


@pages_bp.get("/transactions")
@admin_required
def transactions_page():
    return render_template("transactions.html", active_page="transactions")
