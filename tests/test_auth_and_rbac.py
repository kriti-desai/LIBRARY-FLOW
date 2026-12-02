"""
Comprehensive Authentication & Role-Based Access Control (Step 5) tests for LIBRARY FLOW.
"""

import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import create_app
from services import (
    ROLE_ADMIN,
    ROLE_STUDENT,
    AuthService,
    EmailSettings,
    LibraryService,
    ReminderService,
)


class TestAuthAndRBAC(unittest.TestCase):
    ADMIN_USER = "admin_user"
    ADMIN_PASS = "StrongAdminPass123!"
    STU1_PASS = "StudentOnePass123!"
    STU2_PASS = "StudentTwoPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "auth_test_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.admin_client = self._login_json(self.app, self.ADMIN_USER, self.ADMIN_PASS)

        # Seed 2 books and 2 existing students (S201 with email, S202 without email)
        self.admin_client.post(
            "/api/books",
            json={
                "book_id": "B101",
                "title": "Introduction to Algorithms",
                "author": "Cormen",
                "category": "Algorithms",
                "total_copies": 2,
            },
        )
        self.admin_client.post(
            "/api/books",
            json={
                "book_id": "B102",
                "title": "Operating Systems",
                "author": "Silberschatz",
                "category": "Systems",
                "total_copies": 1,
            },
        )
        self.admin_client.post(
            "/api/students",
            json={
                "student_id": "S201",
                "name": "Aarav Sharma",
                "department": "CSE",
                "borrowing_limit": 3,
                "priority": 1,
                "email": "aarav@university.edu",
            },
        )
        self.admin_client.post(
            "/api/students",
            json={
                "student_id": "S202",
                "name": "Diya Patel",
                "department": "ECE",
                "borrowing_limit": 2,
                "priority": 2,
            },
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _login_json(self, app_instance, username: str, password: str):
        client = app_instance.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": username, "password": password},
        )
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def _activate_student(self, student_id: str, name: str, dept: str, password: str, email: str | None = None):
        client = self.app.test_client()
        payload = {
            "student_id": student_id,
            "name": name,
            "department": dept,
            "password": password,
        }
        if email is not None:
            payload["email"] = email
        resp = client.post("/api/auth/activate-student", json=payload)
        self.assertEqual(resp.status_code, 201, resp.get_data(as_text=True))
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client, resp.get_json()["data"]

    def test_admin_setup_no_duplicates_and_password_hash_storage(self) -> None:
        # Restarting create_app with same ADMIN env must not create duplicate admin accounts
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        admins = [u for u in raw["users"] if u["role"] == ROLE_ADMIN]
        self.assertEqual(len(admins), 1)
        self.assertNotEqual(admins[0]["password_hash"], self.ADMIN_PASS)
        self.assertNotIn(self.ADMIN_PASS, json.dumps(raw))

        # No password hashes exposed in /api/auth/me or /api/students
        me = self._login_json(app2, self.ADMIN_USER, self.ADMIN_PASS).get("/api/auth/me").get_json()
        self.assertNotIn("password_hash", json.dumps(me))
        self.assertEqual(me["data"]["user"]["role"], ROLE_ADMIN)

        # Public admin registration endpoint does not exist
        anon = app2.test_client()
        self.assertEqual(anon.get("/api/auth/register-admin").status_code, 404)
        self.assertIn(
            anon.post("/api/auth/register-admin", json={"username": "evil", "password": "Password123!"}).status_code,
            (403, 404),
        )

    def test_login_invalid_credentials_logout_session_fixation_and_expiration(self) -> None:
        anon = self.app.test_client()

        # Invalid username & invalid password
        bad_user = anon.post("/api/auth/login", json={"username": "unknown", "password": self.ADMIN_PASS})
        self.assertEqual(bad_user.status_code, 401)
        bad_pass = anon.post("/api/auth/login", json={"username": self.ADMIN_USER, "password": "WrongPassword1!"})
        self.assertEqual(bad_pass.status_code, 401)

        # HTML login page & CSRF form submission
        login_get = anon.get("/login")
        self.assertEqual(login_get.status_code, 200)
        html = login_get.get_data(as_text=True)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
        self.assertIsNotNone(match)
        pre_csrf = match.group(1)

        # Plant pre-login marker in session to verify session fixation protection (session.clear())
        with anon.session_transaction() as sess:
            sess["attacker_marker"] = "stale_value"

        login_post = anon.post(
            "/login",
            data={"username": self.ADMIN_USER, "password": self.ADMIN_PASS, "csrf_token": pre_csrf},
            follow_redirects=False,
        )
        self.assertEqual(login_post.status_code, 302)
        with anon.session_transaction() as sess:
            self.assertNotIn("attacker_marker", sess)
            self.assertNotEqual(sess.get("csrf_token"), pre_csrf)
            self.assertEqual(sess.get("role"), ROLE_ADMIN)
            new_csrf = sess.get("csrf_token")

        # Cookie flags check
        set_cookie_headers = login_post.headers.getlist("Set-Cookie")
        self.assertTrue(any("HttpOnly" in c and "SameSite=Lax" in c for c in set_cookie_headers))

        # Logout clears session
        logout_resp = anon.post("/api/auth/logout", headers={"X-CSRF-Token": new_csrf})
        self.assertEqual(logout_resp.status_code, 200)
        self.assertEqual(anon.get("/api/auth/me").status_code, 401)

        # Session expiration enforcement
        exp_client = self._login_json(self.app, self.ADMIN_USER, self.ADMIN_PASS)
        with exp_client.session_transaction() as sess:
            sess["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self.assertEqual(exp_client.get("/api/auth/me").status_code, 401)
        self.assertEqual(exp_client.get("/books", follow_redirects=False).status_code, 302)

    def test_student_activation_login_and_existing_record_preservation(self) -> None:
        # Wrong verification fails without fabricating student records
        anon = self.app.test_client()
        self.assertEqual(
            anon.post(
                "/api/auth/activate-student",
                json={
                    "student_id": "S201",
                    "name": "Wrong Name",
                    "department": "CSE",
                    "email": "aarav@university.edu",
                    "password": self.STU1_PASS,
                },
            ).status_code,
            400,
        )
        self.assertEqual(
            anon.post(
                "/api/auth/activate-student",
                json={
                    "student_id": "S999",
                    "name": "Ghost Student",
                    "department": "CSE",
                    "password": self.STU1_PASS,
                },
            ).status_code,
            400,
        )

        # Valid activation for existing student S201 (with email verification)
        stu1_client, act_data = self._activate_student(
            "S201", "Aarav Sharma", "CSE", self.STU1_PASS, email="aarav@university.edu"
        )
        self.assertEqual(act_data["user"]["role"], ROLE_STUDENT)
        self.assertEqual(act_data["user"]["student_id"], "S201")

        # Duplicate self-activation of already-activated student is blocked
        self.assertEqual(
            self.app.test_client().post(
                "/api/auth/activate-student",
                json={
                    "student_id": "S201",
                    "name": "Aarav Sharma",
                    "department": "CSE",
                    "email": "aarav@university.edu",
                    "password": "AnotherPassword123!",
                },
            ).status_code,
            409,
        )

        # Student S201 can also log in via their configured email
        email_login = self._login_json(self.app, "aarav@university.edu", self.STU1_PASS)
        self.assertEqual(email_login.get("/api/auth/me").get_json()["data"]["user"]["student_id"], "S201")

        # Admin can provision login for S202 (who has NO email) without fabricating email
        prov = self.admin_client.post(
            "/api/auth/admin/student-accounts",
            json={"student_id": "S202", "password": self.STU2_PASS},
        )
        self.assertEqual(prov.status_code, 201)
        stu2_client = self._login_json(self.app, "S202", self.STU2_PASS)
        dash2 = stu2_client.get("/api/student/dashboard").get_json()["data"]
        self.assertIsNone(dash2["profile"]["email"])
        self.assertEqual(dash2["profile"]["student_id"], "S202")

        # Existing student count remains 2 (no duplicate students fabricated)
        students = self.admin_client.get("/api/students").get_json()["data"]["students"]
        self.assertEqual(len(students), 2)
        self.assertNotIn("password_hash", json.dumps(students))

    def test_unauthenticated_and_rbac_route_protections(self) -> None:
        self._activate_student(
            "S201", "Aarav Sharma", "CSE", self.STU1_PASS, email="aarav@university.edu"
        )
        stu_client = self._login_json(self.app, "S201", self.STU1_PASS)
        anon = self.app.test_client()

        # 1. Unauthenticated access rejected
        for page in ("/", "/books", "/scan", "/students", "/requests", "/waiting-queue", "/due-dates", "/notifications", "/simulation", "/comparison", "/transactions", "/student", "/student/catalog", "/student/notifications"):
            r = anon.get(page, follow_redirects=False)
            self.assertEqual(r.status_code, 302, f"Expected 302 redirect for {page}")
            self.assertIn("/login", r.headers["Location"])

        for api_get in ("/api/books", "/api/students", "/api/requests", "/api/waiting-lists", "/api/due-dates", "/api/reminders/status", "/api/transactions", "/api/dashboard", "/api/simulation/history", "/api/student/dashboard", "/api/student/notifications", "/api/notifications/student/S201"):
            self.assertEqual(anon.get(api_get).status_code, 401, f"Expected 401 for {api_get}")

        # 2. Admin-only pages & APIs reject STUDENT with 403
        for admin_page in ("/books", "/scan", "/students", "/requests", "/waiting-queue", "/due-dates", "/notifications", "/simulation", "/comparison", "/transactions"):
            self.assertEqual(stu_client.get(admin_page).status_code, 403, f"Expected 403 for {admin_page}")

        admin_only_calls = [
            ("GET", "/api/students", None),
            ("POST", "/api/students", {"student_id": "S999", "name": "X", "department": "CSE"}),
            ("PUT", "/api/students/S201", {"email": "hacked@evil.test"}),
            ("POST", "/api/books", {"book_id": "B999", "title": "X", "author": "Y", "category": "Z", "total_copies": 1}),
            ("PUT", "/api/books/B101", {"title": "Hacked"}),
            ("DELETE", "/api/books/B101", None),
            ("POST", "/api/books/scan/issue", {"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S201", "source": "qr"}),
            ("POST", "/api/books/scan/return", {"payload": "LIBRARY-FLOW:BOOK:B101", "source": "qr"}),
            ("POST", "/api/requests", {"student_id": "S201", "book_id": "B101"}),
            ("GET", "/api/requests", None),
            ("POST", "/api/returns", {"student_id": "S201", "book_id": "B101"}),
            ("GET", "/api/waiting-lists", None),
            ("PUT", "/api/policy", {"policy": "PRIORITY"}),
            ("GET", "/api/transactions", None),
            ("POST", "/api/transactions/undo", None),
            ("GET", "/api/dashboard", None),
            ("GET", "/api/due-dates", None),
            ("GET", "/api/reminders/status", None),
            ("POST", "/api/reminders/run", None),
            ("POST", "/api/system/seed-demo", None),
            ("POST", "/api/system/reset", None),
            ("POST", "/api/simulation/scenarios", {"seed": 1}),
            ("POST", "/api/simulation/run", {"seed": 1}),
            ("POST", "/api/simulation/compare", {"seed": 1}),
            ("GET", "/api/simulation/history", None),
            ("POST", "/api/auth/admin/student-accounts", {"student_id": "S202", "password": "Password123!"}),
        ]
        for method, url, payload in admin_only_calls:
            fn = getattr(stu_client, method.lower())
            resp = fn(url, json=payload) if payload is not None else fn(url)
            self.assertEqual(resp.status_code, 403, f"Expected 403 for STUDENT {method} {url}")

        # 3. Student can access own portal pages & read-only book catalog / Inspect scan
        for stu_page in ("/student", "/student/catalog", "/student/notifications"):
            self.assertEqual(stu_client.get(stu_page).status_code, 200)
        self.assertEqual(stu_client.get("/api/books").status_code, 200)
        self.assertEqual(stu_client.get("/api/books/search?q=B101&mode=binary").status_code, 200)
        self.assertEqual(
            stu_client.post("/api/books/scan", json={"payload": "LIBRARY-FLOW:BOOK:B101", "source": "qr"}).status_code,
            200,
        )

        # 4. Student-only pages & APIs reject ADMIN with 403
        self.assertEqual(self.admin_client.get("/student").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/dashboard").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/notifications").status_code, 403)

    def test_student_isolation_notifications_and_csrf_protection(self) -> None:
        self._activate_student(
            "S201", "Aarav Sharma", "CSE", self.STU1_PASS, email="aarav@university.edu"
        )
        self._activate_student("S202", "Diya Patel", "ECE", self.STU2_PASS)
        stu1 = self._login_json(self.app, "S201", self.STU1_PASS)
        stu2 = self._login_json(self.app, "S202", self.STU2_PASS)

        # Admin issues B101 to S201 and B102 to S202, set due soon, and triggers reminders
        self.admin_client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S201", "source": "qr"},
        )
        self.admin_client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B102", "student_id": "S202", "source": "qr"},
        )
        lib = self.app.extensions["library_service"]
        ref_day = datetime.now(timezone.utc)
        with lib.state_lock:
            lib.active_allocations[0]["due_at"] = (ref_day + timedelta(days=1)).isoformat()
            lib.active_allocations[1]["due_at"] = (ref_day + timedelta(days=2)).isoformat()
            lib.save()
        self.assertEqual(self.admin_client.post("/api/reminders/run").status_code, 200)

        # Student dashboard only reflects authenticated student's own loans & notifications
        d1 = stu1.get("/api/student/dashboard").get_json()["data"]
        d2 = stu2.get("/api/student/dashboard").get_json()["data"]
        self.assertEqual([b["book_id"] for b in d1["active_borrowings"]], ["B101"])
        self.assertEqual([b["book_id"] for b in d2["active_borrowings"]], ["B102"])

        n1 = stu1.get("/api/student/notifications").get_json()["data"]["notifications"]
        n2 = stu2.get("/api/student/notifications").get_json()["data"]["notifications"]
        self.assertEqual(len(n1), 1)
        self.assertEqual(len(n2), 1)
        self.assertEqual(n1[0]["student_id"], "S201")
        self.assertEqual(n2[0]["student_id"], "S202")

        # Cross-student notification & read impersonation blocked with 403
        self.assertEqual(stu1.get("/api/notifications/student/S202").status_code, 403)
        self.assertEqual(stu1.post("/api/notifications/student/S202/read-all").status_code, 403)
        self.assertEqual(
            stu1.post(f"/api/notifications/{n2[0]['notification_id']}/read", json={"student_id": "S202"}).status_code,
            403,
        )
        self.assertEqual(
            stu1.post(f"/api/student/notifications/{n2[0]['notification_id']}/read", json={}).status_code,
            403,
        )
        self.assertEqual(
            stu1.post(f"/api/student/notifications/{n1[0]['notification_id']}/read", json={"student_id": "S202"}).status_code,
            403,
        )

        # Owning student can mark their own notification read
        self.assertEqual(
            stu1.post(f"/api/student/notifications/{n1[0]['notification_id']}/read", json={}).status_code,
            200,
        )

        # CSRF protection: missing or wrong X-CSRF-Token on authenticated state-changing call -> 403
        no_csrf_admin = self.app.test_client()
        login_res = no_csrf_admin.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(login_res.status_code, 200)
        # Do NOT attach X-CSRF-Token header
        csrf_fail = no_csrf_admin.post(
            "/api/books",
            json={"book_id": "B888", "title": "T", "author": "A", "category": "C", "total_copies": 1},
        )
        self.assertEqual(csrf_fail.status_code, 403)
        self.assertEqual(csrf_fail.get_json()["error_type"], "ForbiddenError")

        # Resetting library data preserves ADMIN account so admin stays authorized
        self.assertEqual(self.admin_client.post("/api/system/reset").status_code, 200)
        self.assertEqual(self.admin_client.get("/api/auth/me").status_code, 200)

    def test_open_redirect_hardening_and_production_secret_key_requirement(self) -> None:
        from routes.helpers import _safe_next_url

        self.assertEqual(_safe_next_url("/books", "/"), "/books")
        self.assertEqual(_safe_next_url("//evil.com", "/"), "/")
        self.assertEqual(_safe_next_url("/\\evil.com", "/"), "/")
        self.assertEqual(_safe_next_url("https://evil.com", "/"), "/")
        self.assertEqual(_safe_next_url("/books\r\nSet-Cookie: a=1", "/"), "/")

        # Admin logging in with ?next=/student should land on admin home "/" instead of 403
        anon = self.app.test_client()
        login_html = anon.get("/login").get_data(as_text=True)
        csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', login_html).group(1)
        resp = anon.post(
            "/login",
            data={
                "username": self.ADMIN_USER,
                "password": self.ADMIN_PASS,
                "next": "/student",
                "csrf_token": csrf,
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].endswith("/"))

        # Production startup without SECRET_KEY must raise RuntimeError
        with patch.dict(os.environ, {"LIBRARY_FLOW_ENV": "production"}, clear=False):
            os.environ.pop("SECRET_KEY", None)
            with self.assertRaises(RuntimeError):
                create_app({"TESTING": False, "STORE_PATH": str(self.store_path)})


if __name__ == "__main__":
    unittest.main()
