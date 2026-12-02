"""
Phase 5 tests: Frontend Smart Discovery UI, Navigation, Templates, JS & API Integration.
"""

import tempfile
import unittest
from pathlib import Path

from app import create_app


class TestDiscoveryUIPhase5(unittest.TestCase):
    ADMIN_USER = "uiadmin"
    ADMIN_PASS = "UiAdminPass123!"
    STU_PASS = "StudentUiPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "ui_test.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.admin_client = self._login_admin()
        self._seed_catalog_and_students()
        self.stu_client = self._activate_and_login_student("S201", "Aarav UI", "Economics")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _login_admin(self):
        client = self.app.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def _activate_and_login_student(self, student_id: str, name: str, department: str):
        client = self.app.test_client()
        resp = client.post(
            "/api/auth/activate-student",
            json={
                "student_id": student_id,
                "name": name,
                "department": department,
                "password": self.STU_PASS,
            },
        )
        self.assertEqual(resp.status_code, 201)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def _seed_catalog_and_students(self) -> None:
        books = [
            {
                "book_id": "EC1",
                "title": "Economics in One Lesson",
                "author": "Henry Hazlitt",
                "category": "Economics",
                "total_copies": 2,
                "description": "Accessible introduction to incentives and markets.",
                "tags": ["economics", "markets"],
                "difficulty": "Beginner",
                "published_year": 1946,
            },
            {
                "book_id": "OS1",
                "title": "Operating System Concepts",
                "author": "Silberschatz",
                "category": "Systems",
                "total_copies": 1,
                "description": "Processes, memory, and file systems.",
                "tags": ["operating systems", "kernel"],
                "difficulty": "Beginner",
            },
            {
                "book_id": "FC1",
                "title": "Dune",
                "author": "Frank Herbert",
                "category": "Fiction",
                "total_copies": 2,
                "description": "Sci-fi world-building on Arrakis.",
                "tags": ["sci-fi", "classic"],
            },
        ]
        for book in books:
            self.assertEqual(self.admin_client.post("/api/books", json=book).status_code, 201)

        self.assertEqual(
            self.admin_client.post(
                "/api/students",
                json={"student_id": "S201", "name": "Aarav UI", "department": "Economics"},
            ).status_code,
            201,
        )
        self.assertEqual(
            self.admin_client.post(
                "/api/students",
                json={"student_id": "S202", "name": "Diya Peer", "department": "CSE"},
            ).status_code,
            201,
        )

    def test_navigation_rbac_and_all_discovery_pages_render(self) -> None:
        discovery_routes = [
            ("/student/discover", 'data-discovery-page="discover"', "Discover Library Books"),
            ("/student/recommended", 'data-discovery-page="recommended"', "Recommended for You"),
            ("/student/categories", 'data-discovery-page="categories"', "Explore Categories"),
            ("/student/learning-paths", 'data-discovery-page="learning_paths"', "Structured Learning Paths"),
            ("/student/favorites", 'data-discovery-page="favorites"', "Saved Favorite Books"),
            ("/student/progress", 'data-discovery-page="progress"', "Check Topic Progress"),
        ]

        # Authenticated STUDENT can load all 6 Smart Discovery pages + existing dashboard/catalog
        anon = self.app.test_client()
        for url, marker, heading in discovery_routes:
            stu_resp = self.stu_client.get(url)
            self.assertEqual(stu_resp.status_code, 200, f"Failed rendering {url}")
            html = stu_resp.get_data(as_text=True)
            self.assertIn(marker, html)
            self.assertIn(heading, html)
            self.assertIn("SMART DISCOVERY", html)
            self.assertIn("My Learning Progress", html)
            self.assertIn("discovery_shared.js", html)
            self.assertIn("student_discovery.js", html)

            # Admin must NOT access student discovery pages; Unauthenticated redirects to /login
            self.assertEqual(self.admin_client.get(url).status_code, 403)
            self.assertEqual(anon.get(url, follow_redirects=False).status_code, 302)

        # Existing Student Dashboard & Book Catalog still render with discovery hooks
        dash_html = self.stu_client.get("/student").get_data(as_text=True)
        self.assertIn("My Library Dashboard", dash_html)
        self.assertIn("Recommended for You", dash_html)
        self.assertIn("SMART DISCOVERY", dash_html)

        cat_html = self.stu_client.get("/student/catalog").get_data(as_text=True)
        self.assertIn("Library Catalog (Read-Only)", cat_html)
        self.assertIn("discovery_shared.js", cat_html)

        # Admin dashboard & Book Inventory retain admin navigation & do NOT display student SMART DISCOVERY menu
        admin_dash_html = self.admin_client.get("/").get_data(as_text=True)
        self.assertNotIn("SMART DISCOVERY", admin_dash_html)
        self.assertIn("hero-banner", admin_dash_html)
        self.assertIn("hero-svg-3d", admin_dash_html)
        self.assertIn("kpi-icon-3d", admin_dash_html)
        self.assertIn("nav-svg", admin_dash_html)

        for admin_route in (
            "/books",
            "/students",
            "/requests",
            "/waiting-queue",
            "/due-dates",
            "/notifications",
            "/scan",
            "/simulation",
            "/comparison",
            "/transactions",
        ):
            resp = self.admin_client.get(admin_route)
            self.assertEqual(resp.status_code, 200, f"Failed rendering {admin_route}")
            self.assertIn("nav-svg", resp.get_data(as_text=True))

        for public_route in ("/login", "/activate"):
            resp = anon.get(public_route)
            self.assertEqual(resp.status_code, 200, f"Failed rendering {public_route}")
            self.assertIn("auth-shell", resp.get_data(as_text=True))

        self.assertEqual(self.stu_client.get("/student/notifications").status_code, 200)
        self.assertIn("hero-banner-discovery", dash_html)
        self.assertIn("kpi-icon-3d", dash_html)

        admin_books_html = self.admin_client.get("/books").get_data(as_text=True)
        self.assertIn("bookDifficultyInput", admin_books_html)
        self.assertIn("bookTagsInput", admin_books_html)
        self.assertNotIn("SMART DISCOVERY", admin_books_html)

    def test_frontend_js_contracts_and_end_to_end_discovery_workflows(self) -> None:
        # Static asset verification: ensures discovery scripts avoid hardcoded score fabrication
        shared_js = Path("static/js/discovery_shared.js").read_text(encoding="utf-8")
        disc_js = Path("static/js/student_discovery.js").read_text(encoding="utf-8")
        styles_css = Path("static/css/styles.css").read_text(encoding="utf-8")

        for expected_endpoint in (
            "/api/student/discovery",
            "/api/student/recommendations",
            "/api/student/preferences",
            "/api/student/favorites",
            "/api/student/ratings",
            "/api/student/search-history",
            "/api/student/learning-paths",
            "/api/books/",
        ):
            self.assertIn(expected_endpoint, shared_js + disc_js)

        self.assertIn("Unspecified", shared_js + disc_js)
        self.assertIn("progress-track", disc_js)
        self.assertIn(".book-card-grid", styles_css)
        self.assertIn("@media (max-width: 640px)", styles_css)

        # Exercise complete UI API workflow from an authenticated student session
        # 1) Exhaust OS1 so Learning Paths displays unavailable books clearly
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "OS1"}).status_code,
            201,
        )
        # 2) Save preferences, record search, favorite & rate a book, then inspect discovery + paths + progress
        self.assertEqual(
            self.stu_client.put(
                "/api/student/preferences",
                json={"preferred_categories": ["Economics", "Fiction"], "interest_keywords": ["markets"]},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.stu_client.post("/api/student/search-history", json={"query": "world-building"}).status_code,
            201,
        )
        self.assertEqual(
            self.stu_client.post("/api/student/favorites", json={"book_id": "EC1"}).status_code,
            201,
        )
        self.assertEqual(
            self.stu_client.post("/api/student/ratings", json={"book_id": "EC1", "rating": 5}).status_code,
            201,
        )

        # Similar books + anonymized rating check
        self.assertEqual(self.stu_client.get("/api/books/EC1/similar").status_code, 200)
        rating_data = self.stu_client.get("/api/books/EC1/rating").get_json()["data"]["rating"]
        self.assertEqual(rating_data["average_rating"], 5.0)
        self.assertEqual(rating_data["my_rating"], 5)

        # Learning path preserves unavailable OS1 & leaves FC1 Unspecified if queried
        lp_os = self.stu_client.get("/api/student/learning-paths?topic=Operating%20Systems").get_json()["data"]
        self.assertFalse(lp_os["beginner_books"][0]["is_available"])
        lp_fic = self.stu_client.get("/api/student/learning-paths?topic=Fiction").get_json()["data"]
        self.assertEqual(lp_fic["unspecified_books"][0]["book_id"], "FC1")
        prog = self.stu_client.get("/api/student/learning-paths/Economics/progress").get_json()["data"]
        self.assertEqual(prog["progress"]["total_relevant_books"], 1)
        self.assertIn("rather than formal subject mastery", prog["progress"]["progress_note"])


if __name__ == "__main__":
    unittest.main()
