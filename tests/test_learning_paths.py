"""
Phase 4 tests: Learning Path Engine (multi-subject progressive organization,
honest difficulty classification, student reading progress, privacy, and validation).
"""

import json
import tempfile
import unittest
from pathlib import Path

from app import create_app
from services import (
    DIFFICULTY_ADVANCED,
    DIFFICULTY_BEGINNER,
    DIFFICULTY_EXPERT,
    DIFFICULTY_INTERMEDIATE,
    DIFFICULTY_UNSPECIFIED,
    READING_STATUS_COMPLETED_RETURNED,
    READING_STATUS_CURRENTLY_BORROWED,
    READING_STATUS_NOT_STARTED,
    LibraryService,
)


class TestLearningPathsPhase4(unittest.TestCase):
    ADMIN_USER = "lpadmin"
    ADMIN_PASS = "LpAdminPass123!"
    STU_PASS = "StudentLpPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "lp_test.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.admin_client = self._login_admin(self.app)
        self._seed_catalog_and_students()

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

    def _activate_and_login_student(self, student_id: str, name: str, department: str, *, app_instance=None):
        target_app = app_instance or self.app
        client = target_app.test_client()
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
        res = self.admin_client.post(
            "/api/books",
            json={
                "book_id": book_id,
                "title": title,
                "author": author,
                "category": category,
                "total_copies": total_copies,
                "description": description,
                "tags": tags or [],
                "difficulty": difficulty,
                "published_year": published_year,
            },
        )
        self.assertEqual(res.status_code, 201, res.get_json())

    def _seed_catalog_and_students(self) -> None:
        # 1. Full Beginner -> Expert Operating Systems progression (explicit & conservative clues)
        self._add_book(
            "OS1",
            "Operating Systems: Three Easy Pieces",
            "Remzi Arpaci-Dusseau",
            "Systems",
            2,
            description="Foundational guide covering processes, threads, and persistence.",
            tags=["operating systems", "virtualization", "scheduling"],
            difficulty=DIFFICULTY_BEGINNER,
        )
        self._add_book(
            "OS2",
            "Modern Operating Systems",
            "Andrew S. Tanenbaum",
            "Systems",
            1,  # Will be borrowed to test unavailable-but-relevant visibility
            description="Intermediate study of file systems, deadlocks, and security.",
            tags=["operating systems", "file systems"],
            difficulty=DIFFICULTY_INTERMEDIATE,
        )
        self._add_book(
            "OS3",
            "Linux Kernel Internals",
            "Robert Love",
            "Systems",
            2,
            description="Deep architecture of kernel memory management and scheduling.",
            tags=["kernel", "operating systems", "linux"],
            difficulty=DIFFICULTY_ADVANCED,
        )
        self._add_book(
            "OS4",
            "Microkernel Systems Research",
            "Jochen Liedtke",
            "Systems",
            1,
            description="Research-level formal design for high-performance operating systems.",
            tags=["operating systems", "microkernel"],
            difficulty=DIFFICULTY_EXPERT,
        )
        self._add_book(
            "OS5",
            "Unix Reflections",
            "Brian Kernighan",
            "Systems",
            2,
            description="Essays on Unix operating systems history and philosophy.",
            tags=["operating systems", "unix"],
            difficulty=None,  # No explicit level and no level cue -> Unspecified
        )

        # 2. Multi-subject coverage + tag/description matching + conservative clue fallback
        self._add_book(
            "PY1",
            "Python Crash Course",
            "Eric Matthes",
            "Programming",
            2,
            description="Introductory guide for beginners learning Python.",
            tags=["python", "coding"],
            difficulty=None,  # Conservative clue -> Beginner
        )
        self._add_book(
            "EC1",
            "Economics in One Lesson",
            "Henry Hazlitt",
            "Economics",
            2,
            description="Introductory exploration of supply, demand, and policy incentives.",
            tags=["economics", "markets"],
            difficulty=DIFFICULTY_BEGINNER,
        )
        self._add_book(
            "EC2",
            "Capital and Markets",
            "Thomas Piketty",
            "Economics",
            2,
            description="Macroeconomic analysis of wealth distribution and fiscal theory.",
            tags=["economics", "macroeconomics"],
            difficulty=None,  # Unspecified (must NOT be silently promoted)
        )
        self._add_book(
            "PS1",
            "Thinking, Fast and Slow",
            "Daniel Kahneman",
            "Psychology",
            2,
            description="Behavioral psychology examining cognitive biases and decision making.",
            tags=["psychology", "cognition", "heuristics"],
            difficulty=DIFFICULTY_INTERMEDIATE,
        )
        self._add_book(
            "HS1",
            "World Trade Chronicles",
            "Kenneth Pomeranz",
            "History",
            2,
            description="Economic and maritime history detailing spice routes and nineteenth-century finance.",
            tags=["history", "finance", "maritime"],
            difficulty=None,
        )
        self._add_book(
            "EX1",
            "Counterintuitive Cue Title",
            "Expert Author",
            "Mathematics",
            2,
            description="Beginner concepts mentioned in summary, explicitly categorized as Advanced.",
            tags=["calculus", "proofs"],
            difficulty=DIFFICULTY_ADVANCED,  # Explicit metadata overrides clue wording
        )

        for sid, name, dept in (
            ("S201", "Aarav Learner", "CSE"),
            ("S202", "Diya Peer", "Economics"),
        ):
            r = self.admin_client.post(
                "/api/students",
                json={"student_id": sid, "name": name, "department": dept, "borrowing_limit": 5},
            )
            self.assertEqual(r.status_code, 201)

    def test_beginner_to_expert_order_explicit_vs_unspecified_and_unavailable(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Learner", "CSE")
        self._activate_and_login_student("S202", "Diya Peer", "Economics")

        # Diya borrows OS2 -> OS2 has 0 available copies, but remains visible in Operating Systems path
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "OS2"}).status_code,
            201,
        )

        res1 = stu1.get("/api/student/learning-paths?topic=Operating%20Systems")
        self.assertEqual(res1.status_code, 200)
        data1 = res1.get_json()["data"]

        self.assertEqual(data1["topic"], "Operating Systems")
        self.assertEqual(data1["total_relevant_books"], 5)
        self.assertEqual([b["book_id"] for b in data1["beginner_books"]], ["OS1"])
        self.assertEqual([b["book_id"] for b in data1["intermediate_books"]], ["OS2"])
        self.assertEqual([b["book_id"] for b in data1["advanced_books"]], ["OS3"])
        self.assertEqual([b["book_id"] for b in data1["expert_books"]], ["OS4"])
        self.assertEqual([b["book_id"] for b in data1["unspecified_books"]], ["OS5"])

        # Recommended order preserves Beginner -> Intermediate -> Advanced -> Expert -> Unspecified
        self.assertEqual(
            [b["book_id"] for b in data1["recommended_order"]],
            ["OS1", "OS2", "OS3", "OS4", "OS5"],
        )
        self.assertEqual([b["step_number"] for b in data1["recommended_order"]], [1, 2, 3, 4, 5])

        # Original difficulty preserved & OS5 classified honestly as Unspecified
        os5 = data1["unspecified_books"][0]
        self.assertIsNone(os5["difficulty"])
        self.assertEqual(os5["effective_difficulty"], DIFFICULTY_UNSPECIFIED)
        self.assertEqual(os5["difficulty_source"], "unspecified")
        self.assertTrue(any("Unspecified" in msg for msg in data1["limitations"]))

        # Unavailable OS2 remains visible with accurate availability metadata
        os2 = data1["intermediate_books"][0]
        self.assertEqual(os2["available_copies"], 0)
        self.assertFalse(os2["is_available"])
        self.assertIn("Unavailable", os2["availability_label"])

        # Explicit difficulty metadata takes priority over cue wording in EX1
        math_res = stu1.get("/api/student/learning-paths/Mathematics").get_json()["data"]
        self.assertEqual([b["book_id"] for b in math_res["advanced_books"]], ["EX1"])
        self.assertEqual(math_res["advanced_books"][0]["difficulty_source"], "explicit_metadata")

        # Conservative clue fallback on PY1 ("beginners")
        py_res = stu1.get("/api/student/learning-paths/Python").get_json()["data"]
        self.assertEqual([b["book_id"] for b in py_res["beginner_books"]], ["PY1"])
        self.assertIsNone(py_res["beginner_books"][0]["difficulty"])
        self.assertEqual(py_res["beginner_books"][0]["difficulty_source"], "conservative_clue")

        # Deterministic ordering across consecutive requests
        res2 = stu1.get("/api/student/learning-paths?topic=Operating%20Systems").get_json()["data"]
        self.assertEqual(data1["recommended_order"], res2["recommended_order"])

    def test_multi_subject_tag_and_description_matching(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Learner", "CSE")

        econ = stu1.get("/api/student/learning-paths?topic=Economics").get_json()["data"]
        self.assertEqual([b["book_id"] for b in econ["beginner_books"]], ["EC1"])
        self.assertEqual(econ["unspecified_books"][0]["book_id"], "EC2")
        self.assertIn("HS1", [b["book_id"] for b in econ["unspecified_books"]])

        # Match through tags & description across Psychology and History/Finance
        heur = stu1.get("/api/student/learning-paths/heuristics").get_json()["data"]
        self.assertEqual([b["book_id"] for b in heur["intermediate_books"]], ["PS1"])

        fin = stu1.get("/api/student/learning-paths/finance").get_json()["data"]
        self.assertEqual(fin["unspecified_books"][0]["book_id"], "HS1")
        self.assertTrue(any("tags" in r or "description" in r for r in fin["unspecified_books"][0]["reasons"]))

        # Unmatched topic returns empty progression cleanly without fabricating items
        empty_topic = stu1.get("/api/student/learning-paths/Astrophysics").get_json()["data"]
        self.assertEqual(empty_topic["total_relevant_books"], 0)
        self.assertEqual(empty_topic["recommended_order"], [])
        self.assertEqual(empty_topic["progress"]["completion_percentage"], 0.0)

    def test_student_progress_tracking_and_privacy_isolation(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Learner", "CSE")
        stu2 = self._activate_and_login_student("S202", "Diya Peer", "Economics")

        # Aarav borrows & returns OS1 (COMPLETED_RETURNED), currently holds OS3 (CURRENTLY_BORROWED),
        # and Diya holds OS2 -> must NEVER appear in Aarav's reading progress!
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S201", "book_id": "OS1"}).status_code,
            201,
        )
        self.assertEqual(
            self.admin_client.post("/api/returns", json={"student_id": "S201", "book_id": "OS1"}).status_code,
            200,
        )
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S201", "book_id": "OS3"}).status_code,
            201,
        )
        self.assertEqual(
            self.admin_client.post("/api/requests", json={"student_id": "S202", "book_id": "OS2"}).status_code,
            201,
        )

        prog_res = stu1.get("/api/student/learning-paths/Operating%20Systems/progress")
        self.assertEqual(prog_res.status_code, 200)
        prog_data = prog_res.get_json()["data"]

        self.assertEqual(prog_data["student_id"], "S201")
        self.assertEqual(prog_data["total_relevant_books"], 5)
        self.assertEqual(prog_data["progress"]["completed_returned_count"], 1)
        self.assertEqual(prog_data["progress"]["currently_borrowed_count"], 1)
        self.assertEqual(prog_data["progress"]["not_started_count"], 3)
        self.assertEqual(prog_data["progress"]["completion_percentage"], 20.0)
        # Never claim subject mastery simply from borrowing/returning
        self.assertIn("rather than formal subject mastery", prog_data["progress"]["progress_note"])

        status_by_book = {row["book_id"]: row["reading_status"] for row in prog_data["items"]}
        self.assertEqual(status_by_book["OS1"], READING_STATUS_COMPLETED_RETURNED)
        self.assertEqual(status_by_book["OS3"], READING_STATUS_CURRENTLY_BORROWED)
        self.assertEqual(status_by_book["OS2"], READING_STATUS_NOT_STARTED)

        # Diya's own progress reflects only Diya's borrows (OS2 borrowed, OS1/OS3 not started)
        stu2_res = stu2.get("/api/student/learning-paths/Operating%20Systems/progress")
        stu2_prog = stu2_res.get_json()["data"]
        stu2_map = {row["book_id"]: row["reading_status"] for row in stu2_prog["items"]}
        self.assertEqual(stu2_map["OS2"], READING_STATUS_CURRENTLY_BORROWED)
        self.assertEqual(stu2_map["OS1"], READING_STATUS_NOT_STARTED)
        self.assertEqual(stu2_map["OS3"], READING_STATUS_NOT_STARTED)
        self.assertNotIn("S202", prog_res.get_data(as_text=True))
        self.assertNotIn("S201", stu2_res.get_data(as_text=True))

    def test_auth_rbac_topic_validation_empty_catalog_and_legacy_books(self) -> None:
        stu1 = self._activate_and_login_student("S201", "Aarav Learner", "CSE")

        # Authentication & RBAC checks
        anon = self.app.test_client()
        self.assertEqual(anon.get("/api/student/learning-paths?topic=Python").status_code, 401)
        self.assertEqual(self.admin_client.get("/api/student/learning-paths?topic=Python").status_code, 403)
        self.assertEqual(self.admin_client.get("/api/student/learning-paths/Python/progress").status_code, 403)
        self.assertEqual(
            stu1.get("/api/student/learning-paths?topic=Python&student_id=S202").status_code,
            403,
        )
        self.assertEqual(
            stu1.get("/api/student/learning-paths/Python/progress?student_id=S202").status_code,
            403,
        )

        # Invalid topics rejected cleanly with 400
        for bad_topic in ("", "   ", "!!!", "bad\x00topic", "x" * 101):
            self.assertEqual(
                stu1.get(f"/api/student/learning-paths?topic={bad_topic}").status_code,
                400,
                f"Expected 400 for topic={bad_topic!r}",
            )

        # Empty catalog & legacy JSON without optional metadata work cleanly
        empty_dir = tempfile.TemporaryDirectory()
        self.addCleanup(empty_dir.cleanup)
        empty_path = Path(empty_dir.name) / "empty.json"
        empty_app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(empty_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        empty_admin = self._login_admin(empty_app)
        empty_admin.post("/api/students", json={"student_id": "S1", "name": "Empty", "department": "CSE"})
        empty_stu = self._activate_and_login_student("S1", "Empty", "CSE", app_instance=empty_app)
        res_empty = empty_stu.get("/api/student/learning-paths?topic=Physics")
        self.assertEqual(res_empty.status_code, 200)
        self.assertEqual(res_empty.get_json()["data"]["total_relevant_books"], 0)

        # Legacy store without optional Phase 1-3 fields loads and classifies honestly
        legacy_dir = tempfile.TemporaryDirectory()
        self.addCleanup(legacy_dir.cleanup)
        legacy_path = Path(legacy_dir.name) / "legacy.json"
        legacy_payload = {
            "books": [
                {
                    "book_id": "L1",
                    "title": "Operating System Concepts",
                    "author": "Silberschatz",
                    "category": "Systems",
                    "total_copies": 2,
                    "available_copies": 2,
                    "request_count": 0,
                    "created_at": "2026-12-01T12:00:00+00:00",
                },
                {
                    "book_id": "L2",
                    "title": "Linux Notes",
                    "author": "Author",
                    "category": "Systems",
                    "total_copies": 1,
                    "available_copies": 1,
                    "request_count": 0,
                    "created_at": "2026-12-01T12:00:00+00:00",
                },
            ],
            "students": [
                {
                    "student_id": "S9",
                    "name": "Legacy Student",
                    "department": "CSE",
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
        legacy_path.write_text(json.dumps(legacy_payload, indent=2), encoding="utf-8")
        from services import LearningPathService

        lib = LibraryService(legacy_path)
        lp_svc = LearningPathService(lib)
        legacy_lp = lp_svc.generate_learning_path("S9", "Operating Systems")
        self.assertEqual(legacy_lp["total_relevant_books"], 2)
        self.assertEqual([b["book_id"] for b in legacy_lp["beginner_books"]], ["L1"])
        self.assertEqual([b["book_id"] for b in legacy_lp["unspecified_books"]], ["L2"])


if __name__ == "__main__":
    unittest.main()
