"""
Tests for Step 3: Due Date Tracking (automatic 14-day due dates, persistence,
legacy record handling, status evaluation, return timeliness, undo compatibility,
Due Dates dashboard/API, student enrichment, and QR issue confirmation).
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from services import (
    DEFAULT_BORROW_DURATION_DAYS,
    DUE_STATUS_DUE_SOON,
    DUE_STATUS_DUE_TODAY,
    DUE_STATUS_ON_TIME,
    DUE_STATUS_OVERDUE,
    LibraryService,
    compute_due_date_iso,
    evaluate_due_status,
    parse_iso_datetime,
)


class TestDueDateTracking(unittest.TestCase):
    ADMIN_USER = "testadmin"
    ADMIN_PASS = "AdminPass123!"

    def _login_admin(self, app_instance):
        client = app_instance.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "due_dates_test_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.client = self._login_admin(self.app)

        self.client.post(
            "/api/books",
            json={
                "book_id": "B101",
                "title": "Introduction to Algorithms",
                "author": "Thomas H. Cormen",
                "category": "Algorithms",
                "total_copies": 2,
            },
        )
        self.client.post(
            "/api/books",
            json={
                "book_id": "B102",
                "title": "Operating System Concepts",
                "author": "Abraham Silberschatz",
                "category": "Systems",
                "total_copies": 1,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S201",
                "name": "Aarav Sharma",
                "department": "CSE",
                "borrowing_limit": 2,
                "priority": 2,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S202",
                "name": "Diya Patel",
                "department": "ECE",
                "borrowing_limit": 1,
                "priority": 1,
            },
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_default_14_day_due_date_generation_and_configurable_duration(self) -> None:
        self.assertEqual(DEFAULT_BORROW_DURATION_DAYS, 14)

        resp = self.client.post(
            "/api/requests",
            json={"student_id": "S201", "book_id": "B101"},
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()["data"]
        alloc = data["allocation"]
        req = data["request"]
        tx = data["transaction"]

        self.assertIsNotNone(alloc["due_at"])
        self.assertEqual(req["due_at"], alloc["due_at"])
        self.assertEqual(tx["due_at"], alloc["due_at"])

        allocated_dt = parse_iso_datetime(alloc["allocated_at"])
        due_dt = parse_iso_datetime(alloc["due_at"])
        self.assertEqual((due_dt.date() - allocated_dt.date()).days, 14)

        # Waitlisted request must NOT receive a due date while waiting
        self.client.post("/api/requests", json={"student_id": "S201", "book_id": "B102"})
        wait_resp = self.client.post(
            "/api/requests",
            json={"student_id": "S202", "book_id": "B102"},
        )
        self.assertEqual(wait_resp.status_code, 201)
        self.assertEqual(wait_resp.get_json()["data"]["status"], "WAITING")
        self.assertIsNone(wait_resp.get_json()["data"]["request"]["due_at"])

        # Configurable custom borrowing duration via app config
        custom_store = Path(self.temp_dir.name) / "custom_duration.json"
        custom_app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(custom_store),
                "BORROW_DURATION_DAYS": 7,
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        custom_client = self._login_admin(custom_app)
        custom_client.post(
            "/api/books",
            json={"book_id": "B1", "title": "Book 1", "author": "A", "category": "CS", "total_copies": 1},
        )
        custom_client.post(
            "/api/students",
            json={"student_id": "S1", "name": "Student 1", "department": "CSE"},
        )
        custom_issue = custom_client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B1", "student_id": "S1", "source": "qr"},
        ).get_json()["data"]
        self.assertEqual(custom_issue["borrow_duration_days"], 7)
        c_alloc = custom_issue["allocation"]
        self.assertEqual(
            (parse_iso_datetime(c_alloc["due_at"]).date() - parse_iso_datetime(c_alloc["allocated_at"]).date()).days,
            7,
        )

    def test_failed_borrow_attempts_do_not_assign_due_dates(self) -> None:
        # Exhaust S202 (limit=1) with B102
        self.assertEqual(
            self.client.post(
                "/api/books/scan/issue",
                json={"payload": "LIBRARY-FLOW:BOOK:B102", "student_id": "S202", "source": "qr"},
            ).status_code,
            201,
        )
        # Attempt to issue unavailable B102 to S201 -> 409
        fail_unavail = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B102", "student_id": "S201", "source": "qr"},
        )
        self.assertEqual(fail_unavail.status_code, 409)
        # Attempt to exceed S202 limit -> 400
        fail_limit = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S202", "source": "qr"},
        )
        self.assertEqual(fail_limit.status_code, 400)

        due_data = self.client.get("/api/due-dates").get_json()["data"]
        self.assertEqual(due_data["summary"]["total_active"], 1)
        self.assertEqual(due_data["active_borrowings"][0]["book_id"], "B102")

    def test_due_date_persistence_and_legacy_records_without_due_at(self) -> None:
        # Issue B101 to S201 and verify persistence across reload
        issue_res = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S201", "source": "qr"},
        ).get_json()["data"]
        expected_due_at = issue_res["due_at"]

        app_reloaded = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        due_after_restart = self._login_admin(app_reloaded).get("/api/due-dates").get_json()["data"]
        self.assertEqual(due_after_restart["active_borrowings"][0]["due_at"], expected_due_at)

        # Simulate legacy JSON state where active_allocations, requests, and transactions lack `due_at`
        legacy_raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        for alloc in legacy_raw["active_allocations"]:
            alloc.pop("due_at", None)
        for req in legacy_raw["requests"]:
            req.pop("due_at", None)
        for tx in legacy_raw["transactions"]:
            tx.pop("due_at", None)
        self.store_path.write_text(json.dumps(legacy_raw, indent=2), encoding="utf-8")

        legacy_svc = LibraryService(store_path=self.store_path)
        legacy_due = legacy_svc.get_due_date_records()
        self.assertEqual(legacy_due["summary"]["total_active"], 1)
        rec = legacy_due["active_borrowings"][0]
        expected_legacy_due = compute_due_date_iso(rec["allocated_at"], 14)
        self.assertEqual(rec["due_at"], expected_legacy_due)
        self.assertEqual(rec["status"], DUE_STATUS_ON_TIME)

    def test_due_status_categories_on_time_due_soon_due_today_and_overdue(self) -> None:
        ref_now = datetime(2026, 12, 15, 10, 30, tzinfo=timezone.utc)

        # > 2 days remaining -> ON_TIME
        on_time = evaluate_due_status("2026-12-18T08:00:00+00:00", reference_time=ref_now)
        self.assertEqual(on_time["status"], DUE_STATUS_ON_TIME)
        self.assertEqual(on_time["days_remaining"], 3)
        self.assertEqual(on_time["overdue_days"], 0)

        # 2 days remaining -> DUE_SOON
        due_soon_2 = evaluate_due_status("2026-12-17T23:59:00+00:00", reference_time=ref_now)
        self.assertEqual(due_soon_2["status"], DUE_STATUS_DUE_SOON)
        self.assertEqual(due_soon_2["days_remaining"], 2)

        # 1 day remaining -> DUE_SOON
        due_soon_1 = evaluate_due_status("2026-12-16T01:00:00+00:00", reference_time=ref_now)
        self.assertEqual(due_soon_1["status"], DUE_STATUS_DUE_SOON)
        self.assertEqual(due_soon_1["days_remaining"], 1)

        # Same UTC calendar date -> DUE_TODAY
        due_today = evaluate_due_status("2026-12-15T00:05:00+00:00", reference_time=ref_now)
        self.assertEqual(due_today["status"], DUE_STATUS_DUE_TODAY)
        self.assertEqual(due_today["days_remaining"], 0)
        self.assertEqual(due_today["overdue_days"], 0)

        # Past due date -> OVERDUE
        overdue = evaluate_due_status("2026-12-12T18:00:00+00:00", reference_time=ref_now)
        self.assertEqual(overdue["status"], DUE_STATUS_OVERDUE)
        self.assertEqual(overdue["days_remaining"], 0)
        self.assertEqual(overdue["overdue_days"], 3)

    def test_due_dates_dashboard_filters_and_student_enrichment(self) -> None:
        svc = LibraryService(store_path=self.store_path)
        svc.request_book("S201", "B101")
        svc.request_book("S202", "B102")

        # Adjust stored due_at values to test all dashboard filters & student enrichment
        now_utc = datetime.now(timezone.utc)
        svc.active_allocations[0]["due_at"] = (now_utc - timedelta(days=2)).isoformat()  # OVERDUE
        svc.active_allocations[1]["due_at"] = (now_utc + timedelta(days=1)).isoformat()  # DUE_SOON
        svc.save()

        # Page renders cleanly
        page_resp = self.client.get("/due-dates")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("Due Date Tracking", page_resp.get_data(as_text=True))

        # Reload app to pick up updated store
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        c2 = self._login_admin(app2)

        all_due = c2.get("/api/due-dates").get_json()["data"]
        self.assertEqual(all_due["summary"]["overdue_count"], 1)
        self.assertEqual(all_due["summary"]["due_soon_count"], 1)
        # Overdue should be sorted first
        self.assertEqual(all_due["active_borrowings"][0]["status"], DUE_STATUS_OVERDUE)

        overdue_only = c2.get("/api/due-dates?status=OVERDUE").get_json()["data"]
        self.assertEqual(len(overdue_only["active_borrowings"]), 1)
        self.assertEqual(overdue_only["active_borrowings"][0]["student_id"], "S201")

        upcoming_only = c2.get("/api/due-dates?status=UPCOMING").get_json()["data"]
        self.assertEqual(len(upcoming_only["active_borrowings"]), 1)
        self.assertEqual(upcoming_only["active_borrowings"][0]["student_id"], "S202")

        by_student = c2.get("/api/due-dates?student_id=S202").get_json()["data"]
        self.assertEqual(len(by_student["active_borrowings"]), 1)
        self.assertEqual(by_student["active_borrowings"][0]["book_id"], "B102")

        by_book = c2.get("/api/due-dates?book_id=B101").get_json()["data"]
        self.assertEqual(len(by_book["active_borrowings"]), 1)
        self.assertEqual(by_book["active_borrowings"][0]["student_id"], "S201")

        # Student endpoint enriches each student's borrowed_books with due date info
        students_resp = c2.get("/api/students").get_json()["data"]["students"]
        s201 = next(s for s in students_resp if s["student_id"] == "S201")
        self.assertEqual(s201["borrowed_books"][0]["due_status"], DUE_STATUS_OVERDUE)
        self.assertEqual(s201["borrowed_books"][0]["overdue_days"], 2)

    def test_return_preserves_due_history_and_undo_issue_and_undo_return(self) -> None:
        svc = LibraryService(store_path=self.store_path)

        # 1. Issue B102 to S201, waitlist S202
        issue1 = svc.issue_book_by_scan("LIBRARY-FLOW:BOOK:B102", "S201", source="qr")
        self.assertIsNotNone(issue1["due_date"])
        orig_due_at = issue1["allocation"]["due_at"]

        # Waitlist S202 on B102
        wait_res = svc.request_book("S202", "B102")
        self.assertEqual(wait_res["status"], "WAITING")
        self.assertIsNone(wait_res["request"]["due_at"])

        # Force S201's loan to be 3 days overdue, then return via QR scanner
        svc.active_allocations[0]["due_at"] = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
        svc.save()
        preserved_overdue_due_at = svc.active_allocations[0]["due_at"]

        ret_res = svc.return_book_by_scan("LIBRARY-FLOW:BOOK:B102", source="qr")
        self.assertEqual(ret_res["return_status"], DUE_STATUS_OVERDUE)
        self.assertEqual(ret_res["overdue_days"], 3)
        self.assertEqual(ret_res["due_at"], preserved_overdue_due_at)
        self.assertIsNotNone(ret_res["returned_at"])
        # Reallocated to S202 -> S202 now has an active loan with fresh 14-day due_at
        self.assertEqual(ret_res["reallocated_to"]["student_id"], "S202")

        due_records = svc.get_due_date_records()
        # S201 is no longer active; S202 is now active
        self.assertEqual(len(due_records["active_borrowings"]), 1)
        self.assertEqual(due_records["active_borrowings"][0]["student_id"], "S202")
        # Returned transaction history preserves due date and return timeliness
        self.assertEqual(len(due_records["returned_transactions"]), 1)
        ret_hist = due_records["returned_transactions"][0]
        self.assertEqual(ret_hist["student_id"], "S201")
        self.assertEqual(ret_hist["due_at"], preserved_overdue_due_at)
        self.assertEqual(ret_hist["return_status"], DUE_STATUS_OVERDUE)
        self.assertEqual(ret_hist["overdue_days"], 3)

        # 2. Undo RETURN -> restores S201's active allocation WITH original due_at and puts S202 back in waiting list with due_at=None
        svc.undo_last_transaction()
        active_after_undo_ret = svc.get_active_allocations(book_id="B102")
        self.assertEqual(len(active_after_undo_ret), 1)
        self.assertEqual(active_after_undo_ret[0]["student_id"], "S201")
        self.assertEqual(active_after_undo_ret[0]["due_at"], preserved_overdue_due_at)
        s202_req = next(r for r in svc.requests if r["student_id"] == "S202" and r["book_id"] == "B102")
        self.assertEqual(s202_req["status"], "WAITING")
        self.assertIsNone(s202_req["due_at"])

        # 3. Undo WAITLIST and Undo ISSUE -> leaves no active borrowings and clears due_at on cancelled request
        svc.undo_last_transaction()  # undo WAITLIST for S202
        svc.undo_last_transaction()  # undo ISSUE for S201
        self.assertEqual(svc.get_active_allocations(), [])
        s201_req = next(r for r in svc.requests if r["student_id"] == "S201" and r["book_id"] == "B102")
        self.assertEqual(s201_req["status"], "CANCELLED")
        self.assertIsNone(s201_req["due_at"])
        self.assertNotEqual(orig_due_at, "")

    def test_qr_issue_endpoint_includes_due_date_for_confirmation(self) -> None:
        resp = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S201", "source": "qr"},
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()["data"]
        self.assertIn("due_date", data)
        self.assertIn("due_at", data)
        self.assertEqual(data["due_status"], DUE_STATUS_ON_TIME)
        self.assertEqual(data["due_date"], data["due_at"][:10])


if __name__ == "__main__":
    unittest.main()
