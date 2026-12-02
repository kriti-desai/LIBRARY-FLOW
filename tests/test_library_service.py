"""Comprehensive Phase 2 tests for JSON persistence and library business logic."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from persistence import JsonStore
from services import (
    POLICY_FAIRNESS,
    POLICY_FIFO,
    POLICY_PRIORITY,
    STATUS_ALLOCATED,
    STATUS_CANCELLED,
    STATUS_RETURNED,
    STATUS_WAITING,
    BorrowingLimitError,
    ConflictError,
    DuplicateError,
    EmptyUndoStackError,
    LibraryService,
    NotFoundError,
    SimulationService,
    ValidationError,
)


class TestLibraryServicePhase2(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "library_data.json"
        self.lib = LibraryService(self.store_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ------------------------------------------------------------------
    # Book Management Tests
    # ------------------------------------------------------------------
    def test_book_crud_search_and_demand_sorting(self) -> None:
        b1 = self.lib.add_book("B001", "Introduction to Algorithms", "Cormen", "DSA", 3)
        self.assertEqual(b1["available_copies"], 3)
        self.lib.add_book("B002", "Clean Code", "Robert Martin", "Software", 2)
        self.lib.add_book("B003", "Operating Systems", "Silberschatz", "Systems", 1)

        with self.assertRaises(DuplicateError):
            self.lib.add_book("B001", "Dup", "Auth", "Cat", 1)
        with self.assertRaises(ValidationError):
            self.lib.add_book("B004", "Bad Copies", "Auth", "Cat", 0)

        # HashTable lookup & Binary Search lookup
        self.assertEqual(self.lib.get_book("B002")["title"], "Clean Code")
        binary_found = self.lib.search_book_binary("B003")
        self.assertIsNotNone(binary_found)
        self.assertEqual(binary_found["author"], "Silberschatz")
        self.assertIsNone(self.lib.search_book_binary("B999"))

        # Update book details & copies
        updated = self.lib.update_book("B001", title="CLRS Algorithms", total_copies=5)
        self.assertEqual(updated["title"], "CLRS Algorithms")
        self.assertEqual(updated["available_copies"], 5)

        # Bubble sort demonstration
        by_title = self.lib.list_books(sort_by="title", algorithm="bubble")
        self.assertEqual([b["book_id"] for b in by_title], ["B002", "B001", "B003"])

        # Delete book succeeds when no copies borrowed and no waiting list
        removed = self.lib.delete_book("B002")
        self.assertEqual(removed["book_id"], "B002")
        with self.assertRaises(NotFoundError):
            self.lib.get_book("B002")

    def test_cannot_delete_borrowed_or_reduce_below_issued(self) -> None:
        self.lib.add_book("B001", "DSA", "Cormen", "CS", 2)
        self.lib.register_student("S001", "Aarav", "CSE")
        self.lib.request_book("S001", "B001")

        with self.assertRaises(ConflictError):
            self.lib.delete_book("B001")
        with self.assertRaises(ValidationError):
            self.lib.update_book("B001", total_copies=0)

        self.lib.register_student("S002", "Diya", "ECE")
        self.lib.request_book("S002", "B001")
        with self.assertRaises(ConflictError):
            self.lib.update_book("B001", total_copies=1)

        # Cannot delete book while waiting list is non-empty
        self.lib.register_student("S003", "Kabir", "ME")
        self.lib.request_book("S003", "B001")
        self.lib.return_book("S001", "B001")  # auto-reallocates to S003
        self.lib.return_book("S002", "B001")
        self.lib.return_book("S003", "B001")
        self.assertEqual(self.lib.get_book("B001")["available_copies"], 2)
        self.lib.delete_book("B001")

    # ------------------------------------------------------------------
    # Student Management Tests
    # ------------------------------------------------------------------
    def test_student_registration_and_linear_search(self) -> None:
        s1 = self.lib.register_student("S001", "Aarav Sharma", "CSE", borrowing_limit=2, priority=1)
        self.assertEqual(s1["borrowing_limit"], 2)
        self.lib.register_student("S002", "Diya Patel", "ECE", borrowing_limit=3, priority=3)
        self.lib.register_student("S003", "Kabir Rao", "CSE")

        with self.assertRaises(DuplicateError):
            self.lib.register_student("S001", "Duplicate", "CSE")
        with self.assertRaises(ValidationError):
            self.lib.register_student("S004", "Bad Limit", "CSE", borrowing_limit=0)
        with self.assertRaises(ValidationError):
            self.lib.register_student("S004", "Bad Priority", "CSE", priority=9)

        self.assertEqual(self.lib.get_student("S002")["name"], "Diya Patel")
        with self.assertRaises(NotFoundError):
            self.lib.get_student("S999")

        cse = self.lib.search_students(department="CSE")
        self.assertEqual([s["student_id"] for s in cse], ["S001", "S003"])
        by_name = self.lib.search_students(query="diya")
        self.assertEqual([s["student_id"] for s in by_name], ["S002"])

    # ------------------------------------------------------------------
    # Requests, Duplicates, Borrowing Limits & Waiting Lists
    # ------------------------------------------------------------------
    def test_requests_duplicates_and_borrowing_limits(self) -> None:
        self.lib.add_book("B001", "DSA", "Cormen", "CS", 1)
        self.lib.add_book("B002", "DBMS", "Korth", "CS", 1)
        self.lib.add_book("B003", "Networks", "Tanenbaum", "CS", 1)

        self.lib.register_student("S001", "Aarav", "CSE", borrowing_limit=1)
        self.lib.register_student("S002", "Diya", "CSE", borrowing_limit=2)

        # Invalid student / book
        with self.assertRaises(NotFoundError):
            self.lib.request_book("S999", "B001")
        with self.assertRaises(NotFoundError):
            self.lib.request_book("S001", "B999")

        # S001 borrows B001 (reaches limit 1/1)
        res1 = self.lib.request_book("S001", "B001")
        self.assertEqual(res1["status"], STATUS_ALLOCATED)
        self.assertEqual(self.lib.get_book("B001")["available_copies"], 0)

        # Duplicate active allocation rejected
        with self.assertRaises(DuplicateError):
            self.lib.request_book("S001", "B001")

        # Borrowing limit prevents requesting another book
        with self.assertRaises(BorrowingLimitError):
            self.lib.request_book("S001", "B002")

        # S002 requests B001 (waitlisted) and duplicate waitlist rejected
        res2 = self.lib.request_book("S002", "B001")
        self.assertEqual(res2["status"], STATUS_WAITING)
        self.assertEqual(res2["waiting_position"], 1)

        with self.assertRaises(DuplicateError):
            self.lib.request_book("S002", "B001")

    # ------------------------------------------------------------------
    # Allocation Strategies & Automatic Reallocation
    # ------------------------------------------------------------------
    def test_fifo_allocation_and_return_reallocation(self) -> None:
        self.lib.set_policy(POLICY_FIFO)
        self.lib.add_book("B001", "Algorithms", "CLRS", "CS", 1)
        self.lib.register_student("S001", "Holder", "CSE", priority=3)
        self.lib.register_student("S002", "FirstWaiter", "CSE", priority=3)
        self.lib.register_student("S003", "SecondWaiter", "CSE", priority=1)

        self.lib.request_book("S001", "B001")
        self.lib.request_book("S002", "B001")
        self.lib.request_book("S003", "B001")

        self.assertEqual(self.lib.get_waiting_position("B001", "S002"), 1)
        self.assertEqual(self.lib.get_waiting_position("B001", "S003"), 2)

        ret = self.lib.return_book("S001", "B001")
        self.assertIsNotNone(ret["reallocated_to"])
        self.assertEqual(ret["reallocated_to"]["student_id"], "S002")
        self.assertEqual(ret["available_copies"], 0)
        self.assertEqual(self.lib.get_waiting_position("B001", "S003"), 1)

    def test_priority_based_allocation(self) -> None:
        self.lib.set_policy(POLICY_PRIORITY)
        self.lib.add_book("B001", "Algorithms", "CLRS", "CS", 1)
        self.lib.register_student("S001", "Holder", "CSE", priority=3)
        self.lib.register_student("S002", "StandardStudent", "CSE", priority=3)
        self.lib.register_student("S003", "UrgentStudent", "CSE", priority=1)
        self.lib.register_student("S004", "MediumStudent", "CSE", priority=2)

        self.lib.request_book("S001", "B001")
        self.lib.request_book("S002", "B001")
        self.lib.request_book("S003", "B001")
        self.lib.request_book("S004", "B001")

        # Priority 1 must jump ahead of Priority 2 and Priority 3
        waiting = self.lib.get_waiting_list("B001")
        self.assertEqual([w["student_id"] for w in waiting], ["S003", "S004", "S002"])

        ret = self.lib.return_book("S001", "B001")
        self.assertEqual(ret["reallocated_to"]["student_id"], "S003")

        ret2 = self.lib.return_book("S003", "B001")
        self.assertEqual(ret2["reallocated_to"]["student_id"], "S004")

    def test_fairness_aware_allocation_prevents_starvation(self) -> None:
        self.lib.set_policy(POLICY_FAIRNESS)
        self.lib.add_book("B001", "Algorithms", "CLRS", "CS", 1)
        self.lib.add_book("B002", "Filler", "Author", "CS", 10)

        self.lib.register_student("S001", "Holder", "CSE", priority=3)
        self.lib.register_student("S002", "EarlyLowPriority", "CSE", priority=3)
        self.lib.register_student("S003", "LateHighPriority", "CSE", priority=1)
        self.lib.register_student("S004", "NoiseRequester", "CSE", borrowing_limit=20, priority=3)

        # Tick 1: S001 holds B001
        self.lib.request_book("S001", "B001")
        # Tick 2: S002 (priority 3) joins B001 waiting list
        self.lib.request_book("S002", "B001")

        # Advance logical clock via unrelated activity (S002 waits 6+ ticks)
        for _ in range(5):
            self.lib.request_book("S004", "B002")
            self.lib.return_book("S004", "B002")

        # Tick 13: S003 (priority 1) arrives much later!
        self.lib.request_book("S003", "B001")

        # Because S002 waited 11 ticks (3 - 0.5*11 = -2.5 < 1.0), S002 wins!
        waiting = self.lib.get_waiting_list("B001")
        self.assertEqual(waiting[0]["student_id"], "S002")

        ret = self.lib.return_book("S001", "B001")
        self.assertEqual(ret["reallocated_to"]["student_id"], "S002")

    def test_reallocation_skips_ineligible_student_at_limit(self) -> None:
        self.lib.set_policy(POLICY_FIFO)
        self.lib.add_book("B001", "Book 1", "Auth", "CS", 1)
        self.lib.add_book("B002", "Book 2", "Auth", "CS", 1)

        self.lib.register_student("S001", "Holder", "CSE", borrowing_limit=2)
        self.lib.register_student("S002", "WillHitLimit", "CSE", borrowing_limit=1)
        self.lib.register_student("S003", "EligibleNext", "CSE", borrowing_limit=2)

        self.lib.request_book("S001", "B001")
        self.lib.request_book("S002", "B001")  # waitlisted while 0/1 borrowed
        self.lib.request_book("S003", "B001")  # waitlisted behind S002

        # S002 borrows B002 and reaches borrowing limit 1/1
        self.lib.request_book("S002", "B002")

        # When B001 is returned, S002 is skipped (still preserved in queue) and S003 gets it
        ret = self.lib.return_book("S001", "B001")
        self.assertEqual(ret["reallocated_to"]["student_id"], "S003")
        self.assertEqual(self.lib.get_waiting_position("B001", "S002"), 1)

    # ------------------------------------------------------------------
    # Transaction Stack Undo Tests
    # ------------------------------------------------------------------
    def test_undo_issue_waitlist_and_return_with_reallocation(self) -> None:
        self.lib.set_policy(POLICY_FIFO)
        self.lib.add_book("B001", "DSA", "Cormen", "CS", 1)
        self.lib.register_student("S001", "Aarav", "CSE")
        self.lib.register_student("S002", "Diya", "ECE")
        self.lib.register_student("S003", "Kabir", "ME")

        self.lib.request_book("S001", "B001")  # TX 1: ISSUE to S001
        self.lib.request_book("S002", "B001")  # TX 2: WAITLIST S002 (#1)
        self.lib.request_book("S003", "B001")  # TX 3: WAITLIST S003 (#2)

        # Undo TX 3 (WAITLIST S003)
        undo1 = self.lib.undo_last_transaction()
        self.assertEqual(undo1["undone_transaction"]["student_id"], "S003")
        self.assertEqual(self.lib.get_waiting_position("B001", "S003"), -1)
        self.assertEqual(self.lib.get_book("B001")["request_count"], 2)

        # Re-add S003 (#2), then S001 returns -> auto-reallocates to S002!
        self.lib.request_book("S003", "B001")
        self.lib.return_book("S001", "B001")
        self.assertEqual(
            [a["student_id"] for a in self.lib.get_active_allocations(book_id="B001")],
            ["S002"],
        )
        self.assertEqual(self.lib.get_waiting_position("B001", "S003"), 1)

        # Undo the RETURN + auto-reallocation!
        # Must restore S001 as active borrower AND restore S002 to position #1 ahead of S003!
        self.lib.undo_last_transaction()
        self.assertEqual(
            [a["student_id"] for a in self.lib.get_active_allocations(book_id="B001")],
            ["S001"],
        )
        self.assertEqual(self.lib.get_book("B001")["available_copies"], 0)
        waiting = self.lib.get_waiting_list("B001")
        self.assertEqual([w["student_id"] for w in waiting], ["S002", "S003"])

        # Drain remaining undo stack cleanly back to initial book state
        self.lib.undo_last_transaction()  # undo S003 waitlist
        self.lib.undo_last_transaction()  # undo S002 waitlist
        self.lib.undo_last_transaction()  # undo S001 issue
        self.assertEqual(self.lib.get_book("B001")["available_copies"], 1)
        self.assertEqual(self.lib.get_book("B001")["request_count"], 0)
        self.assertEqual(self.lib.get_active_allocations(), [])
        cancelled = self.lib.get_requests(status=STATUS_CANCELLED)
        self.assertGreaterEqual(len(cancelled), 3)

        with self.assertRaises(EmptyUndoStackError):
            self.lib.undo_last_transaction()

    # ------------------------------------------------------------------
    # JSON Persistence Across Reopen Tests
    # ------------------------------------------------------------------
    def test_json_persistence_across_restarts(self) -> None:
        self.lib.set_policy(POLICY_PRIORITY)
        self.lib.add_book("B001", "Algorithms", "Cormen", "CS", 1)
        self.lib.add_book("B002", "Compilers", "Aho", "CS", 2)
        self.lib.register_student("S001", "Aarav", "CSE", priority=2)
        self.lib.register_student("S002", "Diya", "CSE", priority=1)
        self.lib.register_student("S003", "Kabir", "ECE", priority=3)

        self.lib.request_book("S001", "B001")
        self.lib.request_book("S003", "B001")
        self.lib.request_book("S002", "B001")
        self.lib.save_simulation_record({"policy": "PRIORITY", "served": 1})

        # Simulate closing and reopening the app with a brand-new LibraryService instance
        reopened = LibraryService(self.store_path)

        self.assertEqual(reopened.get_policy(), POLICY_PRIORITY)
        self.assertEqual(len(reopened.list_books()), 2)
        self.assertEqual(len(reopened.list_students()), 3)
        self.assertEqual(reopened.get_book("B001")["available_copies"], 0)
        self.assertEqual(reopened.get_book("B001")["request_count"], 3)

        # Priority waiting list preserved across restart (S002 priority 1 ahead of S003 priority 3)
        waiting = reopened.get_waiting_list("B001")
        self.assertEqual([w["student_id"] for w in waiting], ["S002", "S003"])

        # Undo stack & simulation records preserved
        self.assertEqual(len(reopened.get_undo_stack_items()), 3)
        self.assertEqual(len(reopened.get_simulation_records()), 1)

        # Operations continue seamlessly after reopen
        ret = reopened.return_book("S001", "B001")
        self.assertEqual(ret["reallocated_to"]["student_id"], "S002")

        # Demand sorting using Merge Sort still works on reloaded SinglyLinkedList
        by_demand = reopened.get_books_by_demand()
        self.assertEqual(by_demand[0]["book_id"], "B001")
        self.assertEqual(by_demand[0]["request_count"], 3)


class TestCorruptJsonRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_dir = Path(self.temp_dir.name)
        self.store_path = self.store_dir / "library_data.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _backups(self) -> list[Path]:
        return sorted(self.store_dir.glob("library_data.json.corrupt.*.bak"))

    def test_missing_and_empty_files_initialize_without_backup(self) -> None:
        # Missing file
        self.assertFalse(self.store_path.exists())
        lib_missing = LibraryService(self.store_path)
        self.assertTrue(self.store_path.exists())
        self.assertEqual(lib_missing.list_books(), [])
        self.assertEqual(self._backups(), [])

        # Empty / whitespace-only file
        self.store_path.write_text("   \n\t ", encoding="utf-8")
        lib_empty = LibraryService(self.store_path)
        self.assertEqual(lib_empty.list_books(), [])
        self.assertEqual(self._backups(), [])
        parsed = json.loads(self.store_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["meta"]["active_policy"], POLICY_FIFO)

    def test_valid_partial_json_merges_defaults_without_backup(self) -> None:
        partial_payload = {
            "books": [
                {
                    "book_id": "B001",
                    "title": "Algorithms",
                    "author": "Cormen",
                    "category": "CS",
                    "total_copies": 2,
                    "available_copies": 2,
                    "request_count": 0,
                }
            ],
            "meta": {"active_policy": POLICY_PRIORITY},
        }
        self.store_path.write_text(json.dumps(partial_payload), encoding="utf-8")

        lib = LibraryService(self.store_path)
        self.assertEqual(self._backups(), [])
        self.assertEqual(len(lib.list_books()), 1)
        self.assertEqual(lib.get_book("B001")["title"], "Algorithms")
        self.assertEqual(lib.get_policy(), POLICY_PRIORITY)
        self.assertEqual(lib.list_students(), [])

    def test_corrupt_json_variants_quarantined_and_recovered(self) -> None:
        corrupt_cases: list[tuple[str, bytes]] = [
            ("malformed_json", b"{invalid json"),
            ("truncated_json", b'{"books": [{"book_id": "B1"'),
            ("invalid_utf8", b"\xff\xfe\x00\x80"),
            ("root_list", b"[]"),
            ("root_null", b"null"),
            ("root_scalar_int", b"123"),
            ("root_scalar_str", b'"hello"'),
            ("root_scalar_bool", b"true"),
            ("wrong_meta_type", b'{"meta": "bad"}'),
            ("wrong_books_type", b'{"books": "bad"}'),
            ("wrong_waiting_lists_type", b'{"waiting_lists": []}'),
            ("wrong_requests_type", b'{"requests": {}}'),
            ("wrong_meta_counter", b'{"meta": {"tick_counter": "bad"}}'),
            ("malformed_book_missing_id", b'{"books": [{"title": "No ID"}]}'),
            ("malformed_book_non_dict", b'{"books": ["bad-item"]}'),
            ("malformed_student_missing_id", b'{"students": [{"name": "No ID"}]}'),
            (
                "malformed_waiting_entry",
                b'{"waiting_lists": {"B1": [{"student_id": "S1", "base_priority": "bad", "enqueue_tick": 1}]}}',
            ),
            ("malformed_undo_entry", b'{"undo_stack": [{"type": "ISSUE"}]}'),
        ]

        for label, raw_bytes in corrupt_cases:
            with self.subTest(case=label):
                case_dir = self.store_dir / label
                case_dir.mkdir(parents=True, exist_ok=True)
                case_path = case_dir / "library_data.json"
                case_path.write_bytes(raw_bytes)

                with self.assertLogs("persistence.json_store", level="WARNING") as logs:
                    lib = LibraryService(case_path)

                backups = sorted(case_dir.glob("library_data.json.corrupt.*.bak"))
                self.assertEqual(len(backups), 1)
                self.assertEqual(backups[0].read_bytes(), raw_bytes)
                self.assertTrue(any("Quarantined original data" in msg for msg in logs.output))

                # Recovered state is valid, loadable by both services & Flask app, and writable
                self.assertEqual(lib.list_books(), [])
                reopened = LibraryService(case_path)
                self.assertEqual(reopened.list_books(), [])
                sim = SimulationService(store_path=case_path)
                self.assertEqual(sim.list_scenarios(), [])
                app = create_app(
                    {
                        "TESTING": True,
                        "STORE_PATH": str(case_path),
                        "ADMIN_USERNAME": "testadmin",
                        "ADMIN_PASSWORD": "AdminPass123!",
                    }
                )
                client = app.test_client()
                login_resp = client.post(
                    "/api/auth/login",
                    json={"username": "testadmin", "password": "AdminPass123!"},
                )
                self.assertEqual(login_resp.status_code, 200)
                self.assertEqual(client.get("/api/dashboard").status_code, 200)

                lib.add_book("B1", "Clean Recovery", "Author", "CS", 1)
                self.assertEqual(LibraryService(case_path).get_book("B1")["title"], "Clean Recovery")

    def test_original_not_overwritten_when_backup_preservation_fails(self) -> None:
        raw_bytes = b"{corrupt json that must not be lost"
        self.store_path.write_bytes(raw_bytes)

        with patch.object(
            JsonStore, "_preserve_corrupt_backup", side_effect=OSError("disk full")
        ):
            with self.assertLogs("persistence.json_store", level="WARNING") as logs:
                with self.assertRaises(OSError):
                    LibraryService(self.store_path)

        self.assertEqual(self.store_path.read_bytes(), raw_bytes)
        self.assertEqual(self._backups(), [])
        self.assertTrue(any("leaving original file untouched" in msg for msg in logs.output))

    def test_original_not_overwritten_when_backup_verification_fails(self) -> None:
        raw_bytes = b'{"books": "wrong-type"}'
        self.store_path.write_bytes(raw_bytes)

        with patch.object(Path, "is_file", return_value=False):
            with self.assertLogs("persistence.json_store", level="WARNING"):
                with self.assertRaises(OSError):
                    JsonStore(self.store_path).load()

        self.assertEqual(self.store_path.read_bytes(), raw_bytes)


if __name__ == "__main__":
    unittest.main()
