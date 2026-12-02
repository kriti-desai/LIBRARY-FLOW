"""
Phase 3 tests: Personalized Book Recommendation Engine & Discovery Sections.
"""

import tempfile
import unittest
from pathlib import Path

from app import create_app


class TestRecommendationsPhase3(unittest.TestCase):
    ADMIN_USER = "recadmin"
    ADMIN_PASS = "RecAdminPass123!"
    STU_PASS = "StudentRecPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "rec_test.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.admin_client = self._login_admin(self.app)
        self._seed_diverse_catalog_and_students()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _login_admin(self, app_instance):
        client = app_instance.test_client()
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

    def _add_book(
        self,
        book_id: str,
        title: str,
        author: str,
        category: str,
        total_copies: int,
        *,
        description: str = "",
        tags: list[str] | None = None,
        difficulty: str | None = None,
        published_year: int | None = None,
    ) -> None:
        payload = {
            "book_id": book_id,
            "title": title,
            "author": author,
            "category": category,
            "total_copies": total_copies,
            "description": description,
            "tags": tags or [],
            "difficulty": difficulty,
            "published_year": published_year,
        }
        res = self.admin_client.post("/api/books", json=payload)
        self.assertEqual(res.status_code, 201, res.get_json())

    def _seed_diverse_catalog_and_students(self) -> None:
        # Cover broad technical & non-technical categories
        self._add_book(
            "B101",
            "Dune",
            "Frank Herbert",
            "Fiction",
            2,
            description="Epic science fiction novel about desert ecology, politics, and spice on Arrakis.",
            tags=["sci-fi", "world-building", "ecology"],
            published_year=1965,
        )
        self._add_book(
            "B102",
            "Foundation",
            "Isaac Asimov",
            "Science Fiction",
            2,
            description="Galactic empire sci-fi novel centered on psychohistory and civilization building.",
            tags=["sci-fi", "world-building", "empire"],
            published_year=1951,
        )
        self._add_book(
            "B103",
            "Freakonomics",
            "Steven Levitt",
            "Economics",
            2,
            description="Hidden incentives and empirical storytelling in everyday behavioral economics.",
            tags=["behavioral economics", "incentives", "markets"],
            published_year=2005,
        )
        self._add_book(
            "B104",
            "Good Strategy Bad Strategy",
            "Richard Rumelt",
            "Business",
            2,
            description="Practical business leadership and strategic decision frameworks for organizations.",
            tags=["strategy", "leadership", "markets"],
            published_year=2011,
        )
        self._add_book(
            "B105",
            "Operating System Concepts",
            "Abraham Silberschatz",
            "Systems",
            2,
            description="Processes, threads, scheduling, virtual memory, and kernel architecture.",
            tags=["operating systems", "kernel", "virtual memory"],
            difficulty="Beginner",
            published_year=2018,
        )
        self._add_book(
            "B106",
            "Clean Code",
            "Robert C. Martin",
            "Programming",
            2,
            description="Craftsmanship, modular design, refactoring, and readable software engineering.",
            tags=["software design", "refactoring", "clean code"],
            difficulty="Beginner",
            published_year=2008,
        )
        self._add_book(
            "B107",
            "A Short History of Nearly Everything",
            "Bill Bryson",
            "Science",
            2,
            description="Accessible journey across physics, geology, chemistry, and cosmology.",
            tags=["science", "cosmos", "physics"],
            published_year=2003,
        )
        self._add_book(
            "B108",
            "Steve Jobs",
            "Walter Isaacson",
            "Biographies",
            2,
            description="Biography of Apple co-founder covering innovation, technology, and design.",
            tags=["biography", "innovation", "design"],
            published_year=2011,
        )
        self._add_book(
            "B109",
            "Atomic Habits",
            "James Clear",
            "Self-Development",
            1,
            description="Tiny habits and compounding behavioral systems for long-term improvement.",
            tags=["habits", "productivity", "behavioral"],
            published_year=2018,
        )
        self._add_book(
            "B110",
            "1984",
            "George Orwell",
            "Novels",
            1,  # Will be borrowed to test zero-copy exclusion
            description="Dystopian literature classic exploring surveillance and authoritarianism.",
            tags=["classic", "dystopia", "literature"],
            published_year=1949,
        )
        self._add_book(
            "B111",
            "Linear Algebra Done Right",
            "Sheldon Axler",
            "Mathematics",
            2,
            description="Rigorous vector spaces, eigenvalues, and linear operators.",
            tags=["linear algebra", "vectors", "proofs"],
            difficulty="Intermediate",
            published_year=2015,
        )
        self._add_book(
            "B112",
            "Sapiens",
            "Yuval Noah Harari",
            "History",
            2,
            description="Brief history of humankind from cognitive revolution to modern economics.",
            tags=["human history", "society", "civilization"],
            published_year=2014,
        )

        for sid, name, dept in (
            ("S201", "Aarav Fiction", "Literature"),
            ("S202", "Diya Econ", "Economics"),
            ("S203", "Kabir Tech", "CSE"),
            ("S204", "Meera Cold", "GeneralStudies"),
        ):
            r = self.admin_client.post(
                "/api/students",
                json={"student_id": sid, "name": name, "department": dept, "borrowing_limit": 5},
            )
            self.assertEqual(r.status_code, 201)

    def test_divergent_interests_across_technical_and_non_technical_categories(self) -> None:
        stu_fic = self._activate_and_login_student("S201", "Aarav Fiction", "Literature")
        stu_econ = self._activate_and_login_student("S202", "Diya Econ", "Economics")
        stu_tech = self._activate_and_login_student("S203", "Kabir Tech", "CSE")

        stu_fic.put(
            "/api/student/preferences",
            json={
                "preferred_categories": ["Fiction", "Science Fiction", "Novels"],
                "interest_keywords": ["world-building", "dystopia"],
            },
        )
        stu_econ.put(
            "/api/student/preferences",
            json={
                "preferred_categories": ["Economics", "Business"],
                "interest_keywords": ["markets", "strategy"],
            },
        )
        stu_tech.put(
            "/api/student/preferences",
            json={
                "preferred_categories": ["Programming", "Systems"],
                "interest_keywords": ["kernel", "refactoring"],
            },
        )

        rec_fic = stu_fic.get("/api/student/recommendations?limit=5").get_json()["data"]["recommendations"]
        rec_econ = stu_econ.get("/api/student/recommendations?limit=5").get_json()["data"]["recommendations"]
        rec_tech = stu_tech.get("/api/student/recommendations?limit=5").get_json()["data"]["recommendations"]

        fic_top_ids = [b["book_id"] for b in rec_fic[:3]]
        econ_top_ids = [b["book_id"] for b in rec_econ[:3]]
        tech_top_ids = [b["book_id"] for b in rec_tech[:3]]

        self.assertTrue({"B101", "B102"}.issubset(set(fic_top_ids)), f"Got {fic_top_ids}")
        self.assertTrue({"B103", "B104"}.issubset(set(econ_top_ids)), f"Got {econ_top_ids}")
        self.assertTrue({"B105", "B106"}.issubset(set(tech_top_ids)), f"Got {tech_top_ids}")

        # Verify distinct top picks and honest explanations
        self.assertNotEqual(fic_top_ids[0], econ_top_ids[0])
        self.assertNotEqual(econ_top_ids[0], tech_top_ids[0])
        for rec_list in (rec_fic, rec_econ, rec_tech):
            for item in rec_list:
                self.assertTrue(len(item["reasons"]) >= 1)

    def test_favorites_ratings_borrowing_history_and_exclusions(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Fiction", "Literature")
        stu2 = self._activate_and_login_student("S202", "Diya Econ", "Economics")

        # Exhaust B110 by issuing to S202, and borrow+return B101 for S201
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "B110"}).status_code,
            201,
        )
        # S201 puts herself on waitlist for B110 (exhausted)
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S201", "book_id": "B110"}).status_code,
            201,
        )
        # S201 borrows B105 and returns it (past borrowing history -> Systems)
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S201", "book_id": "B105"}).status_code,
            201,
        )
        self.assertEqual(
            self.admin_client.post("/api/returns", json={"student_id": "S201", "book_id": "B105"}).status_code,
            200,
        )
        # S201 currently holds B103 active
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S201", "book_id": "B103"}).status_code,
            201,
        )

        # Favorite-based signal: S201 favorites B101 (Dune), and rates B107 (Science) 5 stars
        stu1.post("/api/student/favorites", json={"book_id": "B101"})
        stu1.post("/api/student/ratings", json={"book_id": "B107", "rating": 5})

        # Negative rating signal: S201 dislikes B103 (Economics, 1 star) -> Business/Economics penalized
        stu1.post("/api/student/ratings", json={"book_id": "B103", "rating": 1})

        # Search history reinforces programming/clean code
        stu1.post("/api/student/search-history", json={"query": "refactoring"})

        res = stu1.get("/api/student/recommendations?limit=12").get_json()["data"]
        rec_ids = [b["book_id"] for b in res["recommendations"]]

        # Active borrowed (B103), waitlisted (B110), and previously returned (B105) must be excluded by default
        self.assertNotIn("B103", rec_ids)
        self.assertNotIn("B110", rec_ids)
        self.assertNotIn("B105", rec_ids)
        self.assertGreaterEqual(res["filters_applied"]["excluded_borrowed_or_waitlisted"], 2)
        self.assertGreaterEqual(res["filters_applied"]["excluded_already_read"], 1)

        # Favorite seed B101 should recommend B102 (Foundation) with accurate favorite reason
        b102 = next(b for b in res["recommendations"] if b["book_id"] == "B102")
        self.assertTrue(
            any("favorite book 'Dune'" in r for r in b102["reasons"]),
            b102["reasons"],
        )

        # Returned Systems book B105 + search "refactoring" should explain B106 accurately (and never lie about disliked B103)
        b106 = next(b for b in res["recommendations"] if b["book_id"] == "B106")
        joined_b106 = " | ".join(b106["reasons"])
        self.assertIn("Operating System Concepts", joined_b106)
        self.assertIn("refactoring", joined_b106)
        for item in res["recommendations"]:
            self.assertNotIn("Freakonomics", " ".join(item["reasons"]))

        # Highly-rated Science book B107 should boost related Mathematics B111
        b111 = next(b for b in res["recommendations"] if b["book_id"] == "B111")
        self.assertTrue(
            any("Short History" in r and "rated highly" in r for r in b111["reasons"]),
            b111["reasons"],
        )

        # Verify availability filtering hides 0-copy books by default unless include_unavailable=true
        # Exhaust B109 by issuing to S202
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "B109"}).status_code,
            201,
        )
        res_avail = stu1.get("/api/student/recommendations?limit=20").get_json()["data"]
        self.assertNotIn("B109", [b["book_id"] for b in res_avail["recommendations"]])
        res_with_unavail = stu1.get(
            "/api/student/recommendations?limit=20&include_unavailable=true"
        ).get_json()["data"]
        self.assertIn("B109", [b["book_id"] for b in res_with_unavail["recommendations"]])

    def test_cold_start_and_ranking_stability(self) -> None:
        # S204 has zero history, zero favorites, zero search history, generic department
        cold = self._activate_and_login_student("S204", "Meera Cold", "GeneralStudies")
        stu_other = self._activate_and_login_student("S202", "Diya Econ", "Economics")

        # High community rating + existing demand boosts popular quality books in cold start
        stu_other.post("/api/student/ratings", json={"book_id": "B112", "rating": 5})

        r1 = cold.get("/api/student/recommendations?limit=6").get_json()["data"]
        r2 = cold.get("/api/student/recommendations?limit=6").get_json()["data"]

        self.assertTrue(r1["cold_start"])
        self.assertEqual(len(r1["recommendations"]), 6)
        # Never fabricate favorite or borrowing-history explanations for a cold-start student
        for item in r1["recommendations"]:
            joined = " ".join(item["reasons"]).lower()
            self.assertNotIn("favorite", joined)
            self.assertNotIn("borrowing history", joined)
            self.assertNotIn("recent search", joined)

        # Ranking stability across consecutive runs
        self.assertEqual(
            [(b["book_id"], b["score"]) for b in r1["recommendations"]],
            [(b["book_id"], b["score"]) for b in r2["recommendations"]],
        )

        # High community rated B112 explains its rating honestly
        b112 = next((b for b in r1["recommendations"] if b["book_id"] == "B112"), None)
        self.assertIsNotNone(b112)
        self.assertTrue(any("Highly rated by library readers" in r for r in b112["reasons"]))

    def test_similar_books_discovery_feed_and_privacy_isolation(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Fiction", "Literature")
        stu2 = self._activate_and_login_student("S202", "Diya Econ", "Economics")

        stu1.put("/api/student/preferences", json={"preferred_categories": ["Fiction"]})
        stu1.post("/api/student/favorites", json={"book_id": "B101"})
        stu2.post("/api/student/favorites", json={"book_id": "B103"})
        stu2.post("/api/student/ratings", json={"book_id": "B101", "rating": 5})

        # Both S201 and S202 borrow B103 & B104 to generate anonymized co-borrowing link
        self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "B103"})
        self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "B104"})

        # Similar books endpoint for B101 should rank B102 (Foundation) #1
        sim_res = stu1.get("/api/books/B101/similar?limit=4")
        self.assertEqual(sim_res.status_code, 200)
        sim_data = sim_res.get_json()["data"]
        self.assertEqual(sim_data["source_book"]["book_id"], "B101")
        self.assertEqual(sim_data["similar_books"][0]["book_id"], "B102")

        # Discovery feed contains all 6 sections & clear inventory vs publication distinction
        disc_res = stu1.get("/api/student/discovery?limit=5")
        self.assertEqual(disc_res.status_code, 200)
        sections = disc_res.get_json()["data"]["sections"]
        self.assertEqual(
            set(sections.keys()),
            {
                "recommended_for_you",
                "similar_books",
                "explore_categories",
                "recently_added_inventory",
                "discover_something_new",
                "popular_books",
            },
        )
        self.assertEqual(sections["similar_books"]["anchor_book"]["book_id"], "B101")
        self.assertEqual(sections["similar_books"]["items"][0]["book_id"], "B102")
        self.assertIn("created_at", sections["recently_added_inventory"]["note"])
        self.assertIn("not original publication date", sections["recently_added_inventory"]["note"])
        self.assertGreater(sections["explore_categories"]["count"], 5)

        # Discover Something New must exclude Fiction (S201's preferred/favorited category)
        for item in sections["discover_something_new"]["items"]:
            self.assertNotEqual(item["category"], "Fiction")

        # Strict privacy: S201 never sees S202's ID, favorites, or private rating anywhere in responses
        raw_feed = disc_res.get_data(as_text=True)
        raw_sim = sim_res.get_data(as_text=True)
        self.assertNotIn("S202", raw_feed)
        self.assertNotIn("S202", raw_sim)
        self.assertNotIn("Diya", raw_feed)
        b101_sim_for_admin = self.admin_client.get("/api/books/B101/similar").get_data(as_text=True)
        self.assertNotIn("S202", b101_sim_for_admin)
        self.assertNotIn("S201", b101_sim_for_admin)

        # Cross-student override rejected with 403; admin/anonymous rejected from student endpoints
        self.assertEqual(stu1.get("/api/student/recommendations?student_id=S202").status_code, 403)
        self.assertEqual(stu1.get("/api/student/discovery?student_id=S202").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/recommendations").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/discovery").status_code, 403)
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/student/recommendations").status_code, 401)
        self.assertEqual(anon.get("/api/books/B101/similar").status_code, 401)


if __name__ == "__main__":
    unittest.main()
