"""Phase 1 tests: Optional book metadata, validation, search, and backward compatibility."""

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
    LibraryService,
    ValidationError,
)


class TestBookMetadataPhase1(unittest.TestCase):
    ADMIN_USER = "metaadmin"
    ADMIN_PASS = "MetaAdminPass123!"

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "metadata_test.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create_admin_client(self):
        app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        client = app.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return app, client

    def test_legacy_books_without_optional_metadata_load_and_preserve_file(self) -> None:
        legacy_payload = {
            "books": [
                {
                    "book_id": "B101",
                    "title": "Introduction to Algorithms",
                    "author": "Thomas H. Cormen",
                    "category": "Algorithms",
                    "total_copies": 2,
                    "available_copies": 1,
                    "request_count": 3,
                    "created_at": "2026-12-01T12:20:14.227253+00:00",
                },
                {
                    "book_id": "B102",
                    "title": "Operating System Concepts",
                    "author": "Abraham Silberschatz",
                    "category": "Systems",
                    "total_copies": 2,
                    "available_copies": 2,
                    "request_count": 0,
                    "created_at": "2026-12-01T12:20:14.243286+00:00",
                },
            ],
            "students": [],
            "requests": [],
            "active_allocations": [],
            "waiting_lists": {},
            "transactions": [],
            "undo_stack": [],
            "scenarios": [],
            "simulation_records": [],
            "meta": {
                "active_policy": "FIFO",
                "tick_counter": 0,
                "request_seq": 0,
                "allocation_seq": 0,
                "tx_seq": 0,
                "sim_seq": 0,
                "scenario_seq": 0,
            },
        }
        raw_before = json.dumps(legacy_payload, indent=2)
        self.store_path.write_text(raw_before, encoding="utf-8")

        lib = LibraryService(self.store_path)
        self.assertEqual(self.store_path.read_text(encoding="utf-8"), raw_before)

        b101 = lib.get_book("B101")
        self.assertEqual(b101["title"], "Introduction to Algorithms")
        self.assertEqual(b101["description"], "")
        self.assertEqual(b101["tags"], [])
        self.assertIsNone(b101["difficulty"])
        self.assertIsNone(b101["published_year"])

        # Existing 5-argument add_book signature still works
        b103 = lib.add_book("B103", "Sapiens", "Yuval Noah Harari", "History", 2)
        self.assertEqual(b103["description"], "")
        self.assertEqual(b103["tags"], [])
        self.assertIsNone(b103["difficulty"])
        self.assertIsNone(b103["published_year"])

    def test_create_update_and_persist_all_optional_metadata(self) -> None:
        lib = LibraryService(self.store_path)
        created = lib.add_book(
            "B201",
            "Wealth of Nations",
            "Adam Smith",
            "Economics",
            3,
            description="Foundational text on free markets, division of labor, and productivity.",
            tags=["economics", "Markets", "ECONOMICS", "classical theory"],
            difficulty="intermediate",
            published_year=1776,
        )
        self.assertEqual(
            created["description"],
            "Foundational text on free markets, division of labor, and productivity.",
        )
        self.assertEqual(created["tags"], ["economics", "Markets", "classical theory"])
        self.assertEqual(created["difficulty"], DIFFICULTY_INTERMEDIATE)
        self.assertEqual(created["published_year"], 1776)

        # Returned dict must copy tags list defensively
        created["tags"].append("mutated")
        self.assertEqual(
            lib.get_book("B201")["tags"],
            ["economics", "Markets", "classical theory"],
        )

        # Updating only title preserves optional metadata
        updated_title = lib.update_book("B201", title="The Wealth of Nations")
        self.assertEqual(updated_title["difficulty"], DIFFICULTY_INTERMEDIATE)
        self.assertEqual(updated_title["published_year"], 1776)
        self.assertEqual(updated_title["tags"], ["economics", "Markets", "classical theory"])

        # Updating metadata works & atomic rollback protects against invalid update
        with self.assertRaises(ValidationError):
            lib.update_book("B201", title="Should Not Apply", difficulty="Impossible")
        self.assertEqual(lib.get_book("B201")["title"], "The Wealth of Nations")

        updated_meta = lib.update_book(
            "B201",
            description="Updated edition summary.",
            tags="economics, macroeconomics, markets",
            difficulty="Advanced",
            published_year=2003,
        )
        self.assertEqual(updated_meta["description"], "Updated edition summary.")
        self.assertEqual(updated_meta["tags"], ["economics", "macroeconomics", "markets"])
        self.assertEqual(updated_meta["difficulty"], DIFFICULTY_ADVANCED)
        self.assertEqual(updated_meta["published_year"], 2003)

        # Reopening service from JSON preserves metadata
        reopened = LibraryService(self.store_path)
        persisted = reopened.get_book("B201")
        self.assertEqual(persisted["description"], "Updated edition summary.")
        self.assertEqual(persisted["tags"], ["economics", "macroeconomics", "markets"])
        self.assertEqual(persisted["difficulty"], DIFFICULTY_ADVANCED)
        self.assertEqual(persisted["published_year"], 2003)

        # Clearing optional metadata back to empty/None works cleanly
        cleared = reopened.update_book(
            "B201",
            description="",
            tags=[],
            difficulty="",
            published_year=None,
        )
        self.assertEqual(cleared["description"], "")
        self.assertEqual(cleared["tags"], [])
        self.assertIsNone(cleared["difficulty"])
        self.assertIsNone(cleared["published_year"])

    def test_metadata_validation_rules(self) -> None:
        lib = LibraryService(self.store_path)

        # All supported difficulty levels normalize cleanly
        for idx, level in enumerate(
            [DIFFICULTY_BEGINNER, DIFFICULTY_INTERMEDIATE, DIFFICULTY_ADVANCED, DIFFICULTY_EXPERT],
            start=1,
        ):
            rec = lib.add_book(
                f"BL{idx}",
                f"Book {idx}",
                "Author",
                "Science",
                1,
                difficulty=level.upper(),
            )
            self.assertEqual(rec["difficulty"], level)

        # Invalid difficulties rejected
        for bad_diff in ("Easy", "Novice", "Master", 123, True):
            with self.assertRaises(ValidationError):
                lib.add_book("BAD_D", "Title", "Author", "Science", 1, difficulty=bad_diff)

        # Invalid published_year values rejected
        for bad_year in (0, -50, 999, 3000, "not-a-year", 2020.5, True):
            with self.assertRaises(ValidationError):
                lib.add_book("BAD_Y", "Title", "Author", "History", 1, published_year=bad_year)

        # Invalid tags rejected
        for bad_tags in (
            123,
            {"tag": "fiction"},
            ["valid", 42],
            ["valid", "   "],
            ["x" * 51],
            [f"tag{i}" for i in range(21)],
        ):
            with self.assertRaises(ValidationError):
                lib.add_book("BAD_T", "Title", "Author", "Fiction", 1, tags=bad_tags)

        # Invalid description rejected
        for bad_desc in (123, "a" * 2001, "bad\x00text"):
            with self.assertRaises(ValidationError):
                lib.add_book("BAD_DESC", "Title", "Author", "Fiction", 1, description=bad_desc)

    def test_search_and_api_support_optional_metadata(self) -> None:
        _, client = self._create_admin_client()

        # Create without metadata via API
        r_plain = client.post(
            "/api/books",
            json={
                "book_id": "B301",
                "title": "Dune",
                "author": "Frank Herbert",
                "category": "Fiction",
                "total_copies": 2,
            },
        )
        self.assertEqual(r_plain.status_code, 201)
        plain_book = r_plain.get_json()["data"]["book"]
        self.assertEqual(plain_book["description"], "")
        self.assertEqual(plain_book["tags"], [])
        self.assertIsNone(plain_book["difficulty"])
        self.assertIsNone(plain_book["published_year"])

        # Create with full metadata via API
        r_rich = client.post(
            "/api/books",
            json={
                "book_id": "B302",
                "title": "Operating Systems: Three Easy Pieces",
                "author": "Remzi Arpaci-Dusseau",
                "category": "Systems",
                "total_copies": 3,
                "description": "Hands-on exploration of virtualization, concurrency, and persistence.",
                "tags": ["kernel", "scheduling", "virtual memory"],
                "difficulty": "Beginner",
                "published_year": 2018,
            },
        )
        self.assertEqual(r_rich.status_code, 201)
        rich_book = r_rich.get_json()["data"]["book"]
        self.assertEqual(rich_book["difficulty"], "Beginner")
        self.assertEqual(rich_book["published_year"], 2018)
        self.assertEqual(rich_book["tags"], ["kernel", "scheduling", "virtual memory"])

        # Search matches description & tags
        r_desc = client.get("/api/books/search?q=virtualization")
        self.assertEqual(r_desc.status_code, 200)
        self.assertEqual([b["book_id"] for b in r_desc.get_json()["data"]["books"]], ["B302"])

        r_tag = client.get("/api/books/search?q=scheduling")
        self.assertEqual(r_tag.status_code, 200)
        self.assertEqual([b["book_id"] for b in r_tag.get_json()["data"]["books"]], ["B302"])

        # Binary search remains exact book_id lookup
        r_bin = client.get("/api/books/search?q=B301&mode=binary")
        self.assertEqual(r_bin.status_code, 200)
        self.assertEqual(r_bin.get_json()["data"]["search_mode"], "binary_search")
        self.assertEqual([b["book_id"] for b in r_bin.get_json()["data"]["books"]], ["B301"])

        # API update optional fields while preserving omitted ones
        r_upd = client.put(
            "/api/books/B301",
            json={
                "description": "Classic sci-fi epic set on Arrakis.",
                "tags": ["sci-fi", "classic"],
                "published_year": "1965",
            },
        )
        self.assertEqual(r_upd.status_code, 200)
        upd_book = r_upd.get_json()["data"]["book"]
        self.assertEqual(upd_book["title"], "Dune")
        self.assertEqual(upd_book["published_year"], 1965)
        self.assertEqual(upd_book["tags"], ["sci-fi", "classic"])
        self.assertIsNone(upd_book["difficulty"])

        # API rejects invalid difficulty and published_year cleanly with 400
        r_bad_diff = client.put("/api/books/B301", json={"difficulty": "Legendary"})
        self.assertEqual(r_bad_diff.status_code, 400)

        r_bad_year = client.post(
            "/api/books",
            json={
                "book_id": "B399",
                "title": "Bad Year",
                "author": "Author",
                "category": "General",
                "total_copies": 1,
                "published_year": "abc",
            },
        )
        self.assertEqual(r_bad_year.status_code, 400)


if __name__ == "__main__":
    unittest.main()
