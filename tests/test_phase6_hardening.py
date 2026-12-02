"""
Phase 6 tests: Final Hardening, Auth Rate Limiting, Security Headers,
Orphaned Reference Cleanup, High-Contention Discovery Concurrency, and Deployment Artifacts.
"""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import create_app
from services import DuplicateError, LearningPathService, LibraryService, PreferenceService, RecommendationService


class TestPhase6Hardening(unittest.TestCase):
    ADMIN_USER = "hardeningadmin"
    ADMIN_PASS = "HardeningPass123!"
    STU_PASS = "StudentHard123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "hardening.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _build_app(self, extra_cfg=None):
        cfg = {
            "TESTING": True,
            "STORE_PATH": str(self.store_path),
            "ADMIN_USERNAME": self.ADMIN_USER,
            "ADMIN_PASSWORD": self.ADMIN_PASS,
        }
        if extra_cfg:
            cfg.update(extra_cfg)
        return create_app(cfg)

    def test_auth_rate_limiting_and_security_headers(self) -> None:
        app = self._build_app({"AUTH_RATE_LIMIT_MAX_ATTEMPTS": 3, "AUTH_RATE_LIMIT_WINDOW_SECONDS": 60})
        html_client = app.test_client()

        # Security headers present on HTML responses
        login_get = html_client.get("/login")
        self.assertEqual(login_get.status_code, 200)
        self.assertEqual(login_get.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(login_get.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertEqual(login_get.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")

        # Pre-session API client (no /login cookie yet) sends repeated failed login attempts -> 401 then 429
        api_client = app.test_client()
        for _ in range(3):
            r = api_client.post("/api/auth/login", json={"username": self.ADMIN_USER, "password": "wrong"})
            self.assertEqual(r.status_code, 401)
            self.assertEqual(r.headers.get("Cache-Control"), "no-store")

        r_limited = api_client.post("/api/auth/login", json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS})
        self.assertEqual(r_limited.status_code, 429)
        self.assertEqual(r_limited.get_json()["error_type"], "RateLimitError")

        # Separate app instance resets failure counter upon valid login before threshold
        app2 = self._build_app({"AUTH_RATE_LIMIT_MAX_ATTEMPTS": 3})
        client2 = app2.test_client()
        self.assertEqual(
            client2.post("/api/auth/login", json={"username": self.ADMIN_USER, "password": "wrong"}).status_code,
            401,
        )
        ok_resp = client2.post("/api/auth/login", json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS})
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.headers.get("Cache-Control"), "no-store")

    def test_orphaned_favorite_and_rating_references_handled_safely(self) -> None:
        # Simulate external legacy/manual file containing orphaned favorite/rating book IDs
        payload = {
            "books": [
                {
                    "book_id": "B1",
                    "title": "Valid Book",
                    "author": "Author",
                    "category": "Science",
                    "total_copies": 2,
                    "available_copies": 2,
                    "request_count": 0,
                    "created_at": "2026-12-01T12:00:00+00:00",
                }
            ],
            "students": [
                {
                    "student_id": "S1",
                    "name": "Maya",
                    "department": "Science",
                    "borrowing_limit": 3,
                    "priority": 2,
                    "created_at": "2026-12-01T12:00:00+00:00",
                }
            ],
            "student_preferences": {
                "S1": {
                    "preferred_categories": ["Science"],
                    "interest_keywords": [],
                    "preferred_difficulty": None,
                    "favorite_book_ids": ["B1", "DELETED_BOOK_99"],
                    "recent_searches": [],
                    "updated_at": None,
                }
            },
            "book_ratings": [
                {"student_id": "S1", "book_id": "DELETED_BOOK_99", "rating": 5, "updated_at": None},
                {"student_id": "S1", "book_id": "B1", "rating": 4, "updated_at": None},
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
        self.store_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        lib = LibraryService(self.store_path)
        pref = PreferenceService(lib)
        rec = RecommendationService(lib, pref)

        self.assertEqual(pref.get_preferences("S1")["favorite_book_ids"], ["B1"])
        self.assertEqual(pref.get_favorites("S1")["favorite_book_ids"], ["B1"])
        self.assertEqual([r["book_id"] for r in pref.get_student_ratings("S1")["ratings"]], ["B1"])
        feed = rec.get_discovery_feed("S1")
        self.assertIsNotNone(feed["sections"]["recommended_for_you"])

    def test_concurrent_discovery_recommendations_learning_paths_and_mutations(self) -> None:
        lib = LibraryService(self.store_path)
        pref = PreferenceService(lib)
        rec = RecommendationService(lib, pref)
        lp = LearningPathService(lib)

        for i in range(1, 7):
            lib.add_book(
                f"B{i}",
                f"Systems Book {i}",
                f"Author {i}",
                "Systems" if i % 2 == 0 else "Economics",
                2,
                tags=["systems", "economics", "practice"],
                difficulty="Beginner" if i <= 2 else "Intermediate",
            )
        for sid in ("S1", "S2", "S3"):
            lib.register_student(sid, f"Student {sid}", "CSE", borrowing_limit=5)

        def worker(idx: int) -> None:
            sid = ("S1", "S2", "S3")[idx % 3]
            bid = f"B{(idx % 6) + 1}"
            if idx % 4 == 0:
                try:
                    lib.request_book(sid, bid)
                except DuplicateError:
                    pass
                try:
                    lib.return_book(sid, bid)
                except Exception:
                    pass
            pref.rate_book(sid, bid, (idx % 5) + 1)
            pref.record_search(sid, "systems")
            recs = rec.get_personalized_recommendations(sid, limit=5)
            feed = rec.get_discovery_feed(sid, limit=4)
            path = lp.generate_learning_path(sid, "Systems")
            self.assertEqual(recs["student_id"], sid)
            self.assertEqual(feed["student_id"], sid)
            self.assertEqual(path["student_id"], sid)

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(worker, range(36)))

        # Verify persisted store reloads cleanly and copy invariants hold
        reopened = LibraryService(self.store_path)
        for b in reopened.list_books():
            self.assertGreaterEqual(b["available_copies"], 0)
            self.assertLessEqual(b["available_copies"], b["total_copies"])

    def test_deployment_artifacts_and_documentation_present(self) -> None:
        reqs = Path("requirements.txt").read_text(encoding="utf-8")
        procfile = Path("Procfile").read_text(encoding="utf-8")
        render_yaml = Path("render.yaml").read_text(encoding="utf-8")
        gitignore = Path(".gitignore").read_text(encoding="utf-8")
        readme = Path("README.md").read_text(encoding="utf-8")

        self.assertIn("Flask", reqs)
        self.assertIn("gunicorn", reqs)
        self.assertIn("gunicorn app:app", procfile)
        self.assertIn("--workers 1", procfile)
        self.assertIn("mountPath: /var/data", render_yaml)
        self.assertIn("STORE_PATH", render_yaml)
        self.assertIn("SECRET_KEY", render_yaml)
        self.assertIn(".env", gitignore)
        self.assertIn("*.tmp", gitignore)
        self.assertIn("Single-Worker Concurrency Requirement", readme)
        self.assertIn("Persistent Disk Requirement", readme)


if __name__ == "__main__":
    unittest.main()
