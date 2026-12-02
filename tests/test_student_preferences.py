"""
Phase 2 tests: Student-specific preferences, favorites, book ratings,
bounded privacy-conscious search history, isolation, CSRF, and concurrency.
"""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import create_app
from services import (
    MAX_RECENT_SEARCHES,
    DuplicateError,
    LibraryService,
    NotFoundError,
    PreferenceService,
    ValidationError,
)


class TestStudentPreferencesPhase2(unittest.TestCase):
    ADMIN_USER = "prefadmin"
    ADMIN_PASS = "PrefAdminPass123!"
    STU1_PASS = "StudentOnePass123!"
    STU2_PASS = "StudentTwoPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "prefs_test.json"
        self.app = self._build_app()
        self.admin_client = self._login_admin(self.app)
        self._seed_books_and_students()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _build_app(self):
        return create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )

    def _login_admin(self, app_instance):
        client = app_instance.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def _activate_and_login_student(
        self,
        student_id: str,
        name: str,
        department: str,
        password: str,
        *,
        app_instance=None,
    ):
        target_app = app_instance or self.app
        client = target_app.test_client()
        act = client.post(
            "/api/auth/activate-student",
            json={
                "student_id": student_id,
                "name": name,
                "department": department,
                "password": password,
            },
        )
        self.assertEqual(act.status_code, 201)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = act.get_json()["data"]["csrf_token"]
        return client

    def _login_student(self, student_id: str, password: str, *, app_instance=None, attach_csrf=True):
        target_app = app_instance or self.app
        client = target_app.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": student_id, "password": password},
        )
        self.assertEqual(resp.status_code, 200)
        if attach_csrf:
            client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def _seed_books_and_students(self) -> None:
        books = [
            ("B101", "Dune", "Frank Herbert", "Fiction", 2),
            ("B102", "Freakonomics", "Steven Levitt", "Economics", 2),
            ("B103", "Sapiens", "Yuval Noah Harari", "History", 3),
            ("B104", "Clean Architecture", "Robert C. Martin", "Programming", 2),
        ]
        for bid, title, author, cat, copies in books:
            r = self.admin_client.post(
                "/api/books",
                json={
                    "book_id": bid,
                    "title": title,
                    "author": author,
                    "category": cat,
                    "total_copies": copies,
                },
            )
            self.assertEqual(r.status_code, 201)

        for sid, name, dept in (
            ("S201", "Aarav Sharma", "CSE"),
            ("S202", "Diya Patel", "Economics"),
            ("S203", "Kabir Nair", "History"),
        ):
            r = self.admin_client.post(
                "/api/students",
                json={"student_id": sid, "name": name, "department": dept},
            )
            self.assertEqual(r.status_code, 201)

    def test_preference_persistence_and_validation(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Sharma", "CSE", self.STU1_PASS)

        # Initial default preferences are clean and empty
        r_init = stu1.get("/api/student/preferences")
        self.assertEqual(r_init.status_code, 200)
        init_prefs = r_init.get_json()["data"]["preferences"]
        self.assertEqual(init_prefs["preferred_categories"], [])
        self.assertEqual(init_prefs["interest_keywords"], [])
        self.assertIsNone(init_prefs["preferred_difficulty"])
        self.assertEqual(init_prefs["favorite_book_ids"], [])
        self.assertIsNone(init_prefs["updated_at"])

        # Supports ALL book categories (non-CS & CS) + sanitization & deduplication
        r_upd = stu1.put(
            "/api/student/preferences",
            json={
                "preferred_categories": ["Fiction", "Economics", "fiction", "Self-Development"],
                "interest_keywords": ["behavioral economics", "world-building", "World-Building"],
                "preferred_difficulty": "intermediate",
                "favorite_book_ids": ["B101", "B102"],
            },
        )
        self.assertEqual(r_upd.status_code, 200)
        updated = r_upd.get_json()["data"]["preferences"]
        self.assertEqual(
            updated["preferred_categories"],
            ["Fiction", "Economics", "Self-Development"],
        )
        self.assertEqual(
            updated["interest_keywords"],
            ["behavioral economics", "world-building"],
        )
        self.assertEqual(updated["preferred_difficulty"], "Intermediate")
        self.assertEqual(updated["favorite_book_ids"], ["B101", "B102"])
        self.assertIsNotNone(updated["updated_at"])

        # Validation failures (400) & non-existent favorite book reference (404)
        bad_payloads = [
            {"preferred_difficulty": "ExpertPlus"},
            {"preferred_categories": ["Fiction", "   "]},
            {"preferred_categories": ["x" * 51]},
            {"preferred_categories": [f"Cat{i}" for i in range(21)]},
            {"interest_keywords": [123]},
            {"interest_keywords": ["ok\x00bad"]},
            {"favorite_book_ids": "B101"},
            {"favorite_book_ids": [""]},
        ]
        for bad in bad_payloads:
            self.assertEqual(
                stu1.put("/api/student/preferences", json=bad).status_code,
                400,
                f"Expected 400 for payload {bad}",
            )
        self.assertEqual(
            stu1.put("/api/student/preferences", json={"favorite_book_ids": ["UNKNOWN_BOOK"]}).status_code,
            404,
        )

        # Persists cleanly across app restart
        reopened_app = self._build_app()
        stu1_reopened = self._login_student("S201", self.STU1_PASS, app_instance=reopened_app)
        persisted = stu1_reopened.get("/api/student/preferences").get_json()["data"]["preferences"]
        self.assertEqual(persisted["preferred_categories"], ["Fiction", "Economics", "Self-Development"])
        self.assertEqual(persisted["preferred_difficulty"], "Intermediate")
        self.assertEqual(persisted["favorite_book_ids"], ["B101", "B102"])

    def test_favorites_crud_duplicate_prevention_and_student_isolation(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Sharma", "CSE", self.STU1_PASS)
        stu2 = self._activate_and_login_student("S202", "Diya Patel", "Economics", self.STU2_PASS)

        # Unknown book rejected
        self.assertEqual(
            stu1.post("/api/student/favorites", json={"book_id": "B999"}).status_code,
            404,
        )

        # Add favorites
        r_add = stu1.post("/api/student/favorites", json={"book_id": "B101"})
        self.assertEqual(r_add.status_code, 201)
        self.assertEqual(r_add.get_json()["data"]["favorite_book_ids"], ["B101"])

        # Duplicate favorite prevented (409)
        r_dup = stu1.post("/api/student/favorites", json={"book_id": "B101"})
        self.assertEqual(r_dup.status_code, 409)

        # Student 2 does not see Student 1's favorites
        r_s2 = stu2.get("/api/student/favorites")
        self.assertEqual(r_s2.status_code, 200)
        self.assertEqual(r_s2.get_json()["data"]["favorite_book_ids"], [])

        stu2.post("/api/student/favorites", json={"book_id": "B102"})
        self.assertEqual(
            stu1.get("/api/student/favorites").get_json()["data"]["favorite_book_ids"],
            ["B101"],
        )
        self.assertEqual(
            stu2.get("/api/student/favorites").get_json()["data"]["favorite_book_ids"],
            ["B102"],
        )

        # Removal works and missing removal returns 404
        r_del = stu1.delete("/api/student/favorites/B101")
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(r_del.get_json()["data"]["favorite_book_ids"], [])
        self.assertEqual(stu1.delete("/api/student/favorites/B101").status_code, 404)

    def test_ratings_validation_updates_removal_and_anonymized_aggregates(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Sharma", "CSE", self.STU1_PASS)
        stu2 = self._activate_and_login_student("S202", "Diya Patel", "Economics", self.STU2_PASS)

        # Range & type validation
        for bad_rating in (0, 6, -2, 4.5, True, "bad", None, ""):
            resp = stu1.post(
                "/api/student/ratings",
                json={"book_id": "B101", "rating": bad_rating},
            )
            self.assertEqual(resp.status_code, 400, f"Expected 400 for rating={bad_rating!r}")

        # Unknown book rejected
        self.assertEqual(
            stu1.post("/api/student/ratings", json={"book_id": "B999", "rating": 5}).status_code,
            404,
        )

        # Two students rate B101 -> aggregated without exposing student identities
        r1 = stu1.post("/api/student/ratings", json={"book_id": "B101", "rating": 5})
        self.assertEqual(r1.status_code, 201)
        r2 = stu2.post("/api/student/ratings", json={"book_id": "B101", "rating": 3})
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r2.get_json()["data"]["summary"]["average_rating"], 4.0)
        self.assertEqual(r2.get_json()["data"]["summary"]["rating_count"], 2)

        # Student 1 updates rating via PUT -> still only 1 rating per student per book
        r1_upd = stu1.put("/api/student/ratings/B101", json={"rating": 4})
        self.assertEqual(r1_upd.status_code, 200)
        self.assertEqual(r1_upd.get_json()["data"]["summary"]["average_rating"], 3.5)
        self.assertEqual(r1_upd.get_json()["data"]["summary"]["rating_count"], 2)

        # Anonymized endpoints never expose other students' IDs, names, or individual ratings
        agg_one = stu2.get("/api/books/B101/rating").get_json()["data"]["rating"]
        self.assertEqual(set(agg_one.keys()), {"book_id", "average_rating", "rating_count", "my_rating"})
        self.assertEqual(agg_one["average_rating"], 3.5)
        self.assertEqual(agg_one["rating_count"], 2)
        self.assertEqual(agg_one["my_rating"], 3)

        admin_agg = self.admin_client.get("/api/books/ratings").get_json()["data"]["ratings"]
        self.assertTrue(all("student_id" not in row for row in admin_agg))
        b101_row = next(r for r in admin_agg if r["book_id"] == "B101")
        self.assertEqual(b101_row, {"book_id": "B101", "average_rating": 3.5, "rating_count": 2})

        # Own ratings list contains only calling student's ratings
        s1_list = stu1.get("/api/student/ratings").get_json()["data"]["ratings"]
        self.assertEqual(len(s1_list), 1)
        self.assertEqual(s1_list[0]["rating"], 4)

        # Delete rating updates aggregate and rejects second delete
        del_res = stu1.delete("/api/student/ratings/B101")
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(del_res.get_json()["data"]["summary"]["average_rating"], 3.0)
        self.assertEqual(del_res.get_json()["data"]["summary"]["rating_count"], 1)
        self.assertEqual(stu1.delete("/api/student/ratings/B101").status_code, 404)

    def test_search_history_bounds_sanitization_clearing_and_isolation(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Sharma", "CSE", self.STU1_PASS)
        stu2 = self._activate_and_login_student("S202", "Diya Patel", "Economics", self.STU2_PASS)

        # Sanitization & validation rejections
        for bad_q in ("", "   ", "\x00bad", "x" * 101, 123):
            self.assertEqual(
                stu1.post("/api/student/search-history", json={"query": bad_q}).status_code,
                400,
            )

        # Whitespace collapses & duplicate moves to front (case-insensitive)
        stu1.post("/api/student/search-history", json={"query": "  operating   systems "})
        stu1.post("/api/student/search-history", json={"query": "economics"})
        stu1.post("/api/student/search-history", json={"query": "Operating Systems"})
        hist = stu1.get("/api/student/search-history").get_json()["data"]["recent_searches"]
        self.assertEqual(hist, ["Operating Systems", "economics"])

        # Bounds enforced at MAX_RECENT_SEARCHES (15)
        for i in range(1, 22):
            stu1.post("/api/student/search-history", json={"query": f"topic {i}"})
        hist_bounded = stu1.get("/api/student/search-history").get_json()["data"]
        self.assertEqual(hist_bounded["count"], MAX_RECENT_SEARCHES)
        self.assertEqual(len(hist_bounded["recent_searches"]), MAX_RECENT_SEARCHES)
        self.assertEqual(hist_bounded["recent_searches"][0], "topic 21")
        self.assertEqual(hist_bounded["recent_searches"][-1], "topic 7")

        # Student 2's history stays isolated and unaffected when Student 1 clears
        stu2.post("/api/student/search-history", json={"query": "behavioral finance"})
        r_clear = stu1.delete("/api/student/search-history")
        self.assertEqual(r_clear.status_code, 200)
        self.assertEqual(stu1.get("/api/student/search-history").get_json()["data"]["recent_searches"], [])
        self.assertEqual(
            stu2.get("/api/student/search-history").get_json()["data"]["recent_searches"],
            ["behavioral finance"],
        )

    def test_cross_student_rejection_role_guards_and_csrf_enforcement(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Sharma", "CSE", self.STU1_PASS)
        self._activate_and_login_student("S202", "Diya Patel", "Economics", self.STU2_PASS)

        # Cross-student override attempts via query string or JSON body return 403
        self.assertEqual(stu1.get("/api/student/preferences?student_id=S202").status_code, 403)
        self.assertEqual(
            stu1.put(
                "/api/student/preferences",
                json={"student_id": "S202", "preferred_categories": ["Fiction"]},
            ).status_code,
            403,
        )
        self.assertEqual(
            stu1.post("/api/student/favorites", json={"student_id": "S202", "book_id": "B101"}).status_code,
            403,
        )
        self.assertEqual(
            stu1.post("/api/student/ratings", json={"student_id": "S202", "book_id": "B101", "rating": 5}).status_code,
            403,
        )
        self.assertEqual(
            stu1.post("/api/student/search-history", json={"student_id": "S202", "query": "test"}).status_code,
            403,
        )
        self.assertEqual(stu1.delete("/api/student/search-history?student_id=S202").status_code, 403)

        # Admin & unauthenticated callers cannot access student-only endpoints
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/student/preferences").status_code, 401)
        self.assertEqual(self.admin_client.get("/api/student/preferences").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/favorites").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/ratings").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/search-history").status_code, 403)

        # CSRF enforcement on all state-changing endpoints
        no_csrf_stu1 = self._login_student("S201", self.STU1_PASS, attach_csrf=False)
        self.assertEqual(
            no_csrf_stu1.put("/api/student/preferences", json={"preferred_categories": ["Fiction"]}).status_code,
            403,
        )
        self.assertEqual(
            no_csrf_stu1.post("/api/student/favorites", json={"book_id": "B101"}).status_code,
            403,
        )
        self.assertEqual(
            no_csrf_stu1.post("/api/student/ratings", json={"book_id": "B101", "rating": 4}).status_code,
            403,
        )
        self.assertEqual(
            no_csrf_stu1.post("/api/student/search-history", json={"query": "dune"}).status_code,
            403,
        )
        self.assertEqual(no_csrf_stu1.delete("/api/student/search-history").status_code, 403)

    def test_legacy_json_compatibility_and_book_deletion_cleanup(self) -> None:
        legacy_dir = tempfile.TemporaryDirectory()
        self.addCleanup(legacy_dir.cleanup)
        legacy_path = Path(legacy_dir.name) / "legacy.json"
        legacy_payload = {
            "books": [
                {
                    "book_id": "B1",
                    "title": "Microeconomics",
                    "author": "Pindyck",
                    "category": "Economics",
                    "total_copies": 1,
                    "available_copies": 1,
                    "request_count": 0,
                    "created_at": "2026-12-01T12:00:00+00:00",
                }
            ],
            "students": [
                {
                    "student_id": "S1",
                    "name": "Maya",
                    "department": "Economics",
                    "borrowing_limit": 3,
                    "priority": 2,
                    "created_at": "2026-12-01T12:00:00+00:00",
                }
            ],
            "requests": [],
            "active_allocations": [],
            "waiting_lists": {},
            "transactions": [],
            "undo_stack": [],
            "scenarios": [],
            "simulation_records": [],
            "meta": {"active_policy": "FIFO", "tick_counter": 0},
        }
        raw_before = json.dumps(legacy_payload, indent=2)
        legacy_path.write_text(raw_before, encoding="utf-8")

        lib = LibraryService(legacy_path)
        self.assertEqual(legacy_path.read_text(encoding="utf-8"), raw_before)
        pref_svc = PreferenceService(lib)
        self.assertEqual(pref_svc.get_preferences("S1")["favorite_book_ids"], [])
        self.assertIsNone(pref_svc.get_book_rating_summary("B1")["average_rating"])

        # Deleting a book cleans up its favorites and ratings
        pref_svc.add_favorite("S1", "B1")
        pref_svc.rate_book("S1", "B1", 5)
        lib.delete_book("B1")
        self.assertEqual(pref_svc.get_preferences("S1")["favorite_book_ids"], [])
        self.assertEqual(pref_svc.get_student_ratings("S1")["ratings"], [])
        with self.assertRaises(NotFoundError):
            pref_svc.get_book_rating_summary("B1")

    def test_concurrent_preference_and_rating_updates(self) -> None:
        lib = self.app.extensions["library_service"]
        pref_svc = self.app.extensions["preference_service"]

        student_ids = ["S201", "S202", "S203"]
        book_ids = ["B101", "B102", "B103", "B104"]

        def worker(idx: int) -> None:
            sid = student_ids[idx % len(student_ids)]
            bid = book_ids[idx % len(book_ids)]
            pref_svc.update_preferences(
                sid,
                preferred_categories=[f"Category-{idx % 3}", "General"],
                interest_keywords=[f"kw-{idx % 4}"],
            )
            pref_svc.record_search(sid, f"query {idx}")
            pref_svc.rate_book(sid, bid, (idx % 5) + 1)
            try:
                pref_svc.add_favorite(sid, bid)
            except DuplicateError:
                pass

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(worker, range(30)))

        # Verify persisted JSON is valid and invariants hold
        reopened = LibraryService(self.store_path)
        reopened_pref = PreferenceService(reopened)
        for sid in student_ids:
            hist = reopened_pref.get_search_history(sid)
            self.assertLessEqual(hist["count"], MAX_RECENT_SEARCHES)
            favs = reopened_pref.get_favorites(sid)["favorite_book_ids"]
            self.assertEqual(len(favs), len(set(favs)))

        all_aggs = reopened_pref.get_all_book_rating_summaries()["ratings"]
        self.assertEqual(len(all_aggs), 4)
        for agg in all_aggs:
            self.assertLessEqual(agg["rating_count"], len(student_ids))
            if agg["rating_count"] > 0:
                self.assertGreaterEqual(agg["average_rating"], 1.0)
                self.assertLessEqual(agg["average_rating"], 5.0)


if __name__ == "__main__":
    unittest.main()
