"""
Tests for Step 4: Automatic Book Due-Date Reminders (2-day, 1-day, due-today,
overdue with frequency cooldown, duplicate prevention, persistence, read state,
student isolation, optional SMTP email + failure handling, scheduler singleton,
and security guarantees).
"""

import concurrent.futures
import json
import smtplib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from services import (
    REMINDER_STAGE_1_DAY,
    REMINDER_STAGE_2_DAYS,
    REMINDER_STAGE_DUE_TODAY,
    REMINDER_STAGE_OVERDUE,
    EmailSettings,
    LibraryService,
    ReminderService,
    get_or_start_scheduler,
    stop_all_schedulers,
)


class _FakeSMTPServer:
    def __init__(self, sent_box: list[dict], fail: bool = False) -> None:
        self.sent_box = sent_box
        self.fail = fail
        self.tls_started = False
        self.logged_in = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def starttls(self):
        self.tls_started = True

    def login(self, username: str, password: str):
        self.logged_in = (username, password)

    def send_message(self, msg):
        if self.fail:
            raise smtplib.SMTPException("Simulated SMTP outage")
        self.sent_box.append(
            {
                "from": msg["From"],
                "to": msg["To"],
                "subject": msg["Subject"],
                "body": msg.get_content(),
                "tls": self.tls_started,
                "logged_in": self.logged_in,
            }
        )


class TestDueDateReminders(unittest.TestCase):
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
        self.store_path = Path(self.temp_dir.name) / "reminders_test_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.client = self._login_admin(self.app)

        for bid, title in (
            ("B101", "Algorithms"),
            ("B102", "Operating Systems"),
            ("B103", "Database Systems"),
            ("B104", "Computer Networks"),
            ("B105", "Design Patterns"),
        ):
            self.client.post(
                "/api/books",
                json={
                    "book_id": bid,
                    "title": title,
                    "author": "Author",
                    "category": "CS",
                    "total_copies": 2,
                },
            )

        # S201 has valid email; S202 has no email configured
        self.client.post(
            "/api/students",
            json={
                "student_id": "S201",
                "name": "Aarav Sharma",
                "department": "CSE",
                "borrowing_limit": 5,
                "priority": 1,
                "email": "Aarav.Sharma@University.edu",
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S202",
                "name": "Diya Patel",
                "department": "ECE",
                "borrowing_limit": 5,
                "priority": 2,
            },
        )

    def tearDown(self) -> None:
        stop_all_schedulers()
        self.temp_dir.cleanup()

    def test_reminder_stages_2_day_1_day_due_today_overdue_and_duplicate_prevention(self) -> None:
        svc = LibraryService(store_path=self.store_path)
        svc.request_book("S201", "B101")  # 2 days left
        svc.request_book("S201", "B102")  # 1 day left
        svc.request_book("S201", "B103")  # due today
        svc.request_book("S201", "B104")  # overdue
        svc.request_book("S202", "B105")  # > 2 days left (ON_TIME -> no reminder)

        ref_day = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        svc.active_allocations[0]["due_at"] = (ref_day + timedelta(days=2)).isoformat()
        svc.active_allocations[1]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
        svc.active_allocations[2]["due_at"] = ref_day.isoformat()
        svc.active_allocations[3]["due_at"] = (ref_day - timedelta(days=2)).isoformat()
        svc.active_allocations[4]["due_at"] = (ref_day + timedelta(days=5)).isoformat()
        svc.save()

        reminder_svc = ReminderService(
            library_service=svc,
            email_settings=EmailSettings(enabled=False),
            overdue_interval_days=3,
        )
        first_run = reminder_svc.process_due_reminders(reference_time=ref_day)
        self.assertEqual(first_run["checked_allocations"], 5)
        self.assertEqual(first_run["created_notifications"], 4)
        self.assertEqual(first_run["emails_sent"], 0)
        self.assertEqual(first_run["emails_skipped"], 4)

        stages = {
            n["book_id"]: n["stage"]
            for n in reminder_svc.get_student_notifications("S201")["notifications"]
        }
        self.assertEqual(
            stages,
            {
                "B101": REMINDER_STAGE_2_DAYS,
                "B102": REMINDER_STAGE_1_DAY,
                "B103": REMINDER_STAGE_DUE_TODAY,
                "B104": REMINDER_STAGE_OVERDUE,
            },
        )
        self.assertEqual(
            len(reminder_svc.get_student_notifications("S202")["notifications"]), 0
        )

        # Immediate duplicate run on same date creates 0 new notifications
        second_run = reminder_svc.process_due_reminders(reference_time=ref_day)
        self.assertEqual(second_run["created_notifications"], 0)
        self.assertEqual(second_run["skipped_duplicates"], 4)

        # Overdue cooldown: 1 day later still suppressed (< 3 days); 3 days later sends again
        plus_1_day = reminder_svc.process_due_reminders(reference_time=ref_day + timedelta(days=1))
        # Note: B101 (was 2 days -> now 1 day), B102 (was 1 day -> now due today), B103 (was due today -> now 1d overdue), B104 (overdue within 3d cooldown -> skipped)
        self.assertEqual(plus_1_day["created_notifications"], 3)
        plus_3_days = reminder_svc.process_due_reminders(reference_time=ref_day + timedelta(days=3))
        overdue_b104 = [
            n
            for n in reminder_svc.get_student_notifications("S201")["notifications"]
            if n["book_id"] == "B104" and n["stage"] == REMINDER_STAGE_OVERDUE
        ]
        self.assertEqual(len(overdue_b104), 2)
        self.assertGreaterEqual(plus_3_days["created_notifications"], 1)

    def test_notification_persistence_read_state_and_student_isolation(self) -> None:
        svc = LibraryService(store_path=self.store_path)
        svc.request_book("S201", "B101")
        svc.request_book("S202", "B102")
        ref_day = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        svc.active_allocations[0]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
        svc.active_allocations[1]["due_at"] = ref_day.isoformat()
        svc.save()

        ReminderService(library_service=svc, email_settings=EmailSettings(enabled=False)).process_due_reminders(
            reference_time=ref_day
        )

        # Reload Flask app from persisted JSON -> notifications survive restart & duplicates prevented
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        c2 = self._login_admin(app2)

        s201_resp = c2.get("/api/notifications/student/S201").get_json()["data"]
        s202_resp = c2.get("/api/notifications/student/S202").get_json()["data"]
        self.assertEqual(len(s201_resp["notifications"]), 1)
        self.assertEqual(s201_resp["notifications"][0]["book_id"], "B101")
        self.assertEqual(s201_resp["unread_count"], 1)
        self.assertEqual(len(s202_resp["notifications"]), 1)
        self.assertEqual(s202_resp["notifications"][0]["book_id"], "B102")

        # Cross-student mark-read attempt must be rejected with 403 ForbiddenError
        s201_notif_id = s201_resp["notifications"][0]["notification_id"]
        forbidden = c2.post(
            f"/api/notifications/{s201_notif_id}/read",
            json={"student_id": "S202"},
        )
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.get_json()["error_type"], "ForbiddenError")

        # Owning student marks notification read
        ok_read = c2.post(
            f"/api/notifications/{s201_notif_id}/read",
            json={"student_id": "S201"},
        )
        self.assertEqual(ok_read.status_code, 200)
        self.assertTrue(ok_read.get_json()["data"]["notification"]["is_read"])

        unread_filtered = c2.get("/api/notifications/student/S201?unread_only=true").get_json()["data"]
        self.assertEqual(len(unread_filtered["notifications"]), 0)
        self.assertEqual(unread_filtered["unread_count"], 0)

        # Mark all read for S202
        mark_all = c2.post("/api/notifications/student/S202/read-all")
        self.assertEqual(mark_all.status_code, 200)
        self.assertEqual(mark_all.get_json()["data"]["marked_read"], 1)

        # Arbitrary notification creation from frontend is not exposed
        self.assertEqual(
            c2.post("/api/notifications", json={"student_id": "S201", "message": "fake"}).status_code,
            404,
        )

    def test_optional_smtp_delivery_missing_email_and_smtp_failure_handling(self) -> None:
        # Invalid student email rejected cleanly without fabricating
        bad_email = self.client.post(
            "/api/students",
            json={
                "student_id": "S203",
                "name": "Bad Email",
                "department": "CSE",
                "email": "not-an-email",
            },
        )
        self.assertEqual(bad_email.status_code, 400)

        # Updating existing student S202 with invalid email fails, valid email succeeds
        self.assertEqual(
            self.client.put("/api/students/S202", json={"email": "bad@@example"}).status_code,
            400,
        )

        svc = LibraryService(store_path=self.store_path)
        svc.request_book("S201", "B101")  # has email aarav.sharma@university.edu
        svc.request_book("S202", "B102")  # has no email (None)
        ref_day = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        svc.active_allocations[0]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
        svc.active_allocations[1]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
        svc.save()

        sent_box: list[dict] = []
        settings = EmailSettings(
            enabled=True,
            host="smtp.example.test",
            port=587,
            username="noreply@libraryflow.test",
            password="super-secret-smtp-password",
            use_tls=True,
            from_email="noreply@libraryflow.test",
        )
        # Ensure password never appears in repr or safe status
        self.assertNotIn("super-secret-smtp-password", repr(settings))
        self.assertNotIn("super-secret-smtp-password", json.dumps(settings.to_safe_status()))

        reminder_svc = ReminderService(
            library_service=svc,
            email_settings=settings,
            smtp_factory=lambda host, port, timeout: _FakeSMTPServer(sent_box, fail=False),
        )
        res = reminder_svc.process_due_reminders(reference_time=ref_day)
        self.assertEqual(res["created_notifications"], 2)
        self.assertEqual(res["emails_sent"], 1)
        self.assertEqual(res["emails_skipped"], 1)
        self.assertEqual(len(sent_box), 1)
        self.assertEqual(sent_box[0]["to"], "aarav.sharma@university.edu")

        # Duplicate email prevention on repeat run
        res_dup = reminder_svc.process_due_reminders(reference_time=ref_day)
        self.assertEqual(res_dup["emails_sent"], 0)
        self.assertEqual(len(sent_box), 1)

        # SMTP failure must be handled gracefully while still creating dashboard notification
        svc.request_book("S201", "B103")
        svc.active_allocations[-1]["due_at"] = ref_day.isoformat()
        svc.save()

        failing_svc = ReminderService(
            library_service=svc,
            email_settings=settings,
            smtp_factory=lambda host, port, timeout: _FakeSMTPServer([], fail=True),
        )
        fail_res = failing_svc.process_due_reminders(reference_time=ref_day)
        self.assertEqual(fail_res["created_notifications"], 1)
        self.assertEqual(fail_res["emails_failed"], 1)
        s201_b103 = [
            n
            for n in failing_svc.get_student_notifications("S201")["notifications"]
            if n["book_id"] == "B103"
        ][0]
        self.assertEqual(s201_b103["email_status"], "FAILED")

        # Admin status endpoint must never expose credentials or password
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "EMAIL_SETTINGS": settings,
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        status_json = self._login_admin(app2).get("/api/reminders/status").get_json()
        self.assertNotIn("super-secret-smtp-password", json.dumps(status_json))
        self.assertNotIn("smtp.example.test", json.dumps(status_json))
        self.assertTrue(status_json["data"]["email"]["enabled"])

    def test_concurrent_runs_scheduler_singleton_page_and_legacy_json(self) -> None:
        # Backward compatibility: legacy JSON missing notifications & reminder_history
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        raw.pop("notifications", None)
        raw.pop("reminder_history", None)
        raw["meta"].pop("notification_seq", None)
        raw["meta"].pop("reminder_seq", None)
        for s in raw["students"]:
            s.pop("email", None)
        self.store_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")

        svc = LibraryService(store_path=self.store_path)
        svc.request_book("S201", "B101")
        ref_day = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc)
        svc.active_allocations[0]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
        svc.save()

        rem = ReminderService(library_service=svc, email_settings=EmailSettings(enabled=False))

        # Concurrent reminder executions must only produce 1 notification (no duplicate race)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(rem.process_due_reminders, ref_day) for _ in range(4)]
            results = [f.result() for f in futures]
        self.assertEqual(sum(r["created_notifications"] for r in results), 1)
        self.assertEqual(len(rem.get_student_notifications("S201")["notifications"]), 1)

        # Scheduler singleton guard prevents duplicate scheduler threads for same store_path
        sched1 = get_or_start_scheduler(
            self.store_path, rem, enabled=True, interval_seconds=60, run_on_start=False
        )
        sched2 = get_or_start_scheduler(
            self.store_path, rem, enabled=True, interval_seconds=60, run_on_start=False
        )
        self.assertIsNotNone(sched1)
        self.assertIs(sched1, sched2)
        self.assertTrue(sched1.is_running)
        stop_all_schedulers()
        self.assertFalse(sched1.is_running)

        # /notifications page & POST /api/reminders/run work cleanly
        page = self.client.get("/notifications")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Student Notifications", page.get_data(as_text=True))
        self.assertIn("Admin Reminder Monitoring", page.get_data(as_text=True))

        run_api = self.client.post("/api/reminders/run")
        self.assertEqual(run_api.status_code, 200)
        self.assertTrue(run_api.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()
