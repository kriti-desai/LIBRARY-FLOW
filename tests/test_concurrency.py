"""
Focused concurrency and thread-safety tests for LIBRARY FLOW.

Verifies shared-state synchronization across LibraryService, SimulationService,
AnalyticsService, Flask routes, and atomic JSON persistence.
"""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import create_app
from services import (
    POLICY_FAIRNESS,
    POLICY_FIFO,
    STATUS_ALLOCATED,
    STATUS_WAITING,
    AnalyticsService,
    EmptyUndoStackError,
    LibraryService,
    NotFoundError,
    SimulationService,
    ValidationError,
)


class TestSharedStateConcurrency(unittest.TestCase):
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
        self.store_path = Path(self.temp_dir.name) / "concurrent_data.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_concurrent_requests_for_last_available_copy(self) -> None:
        lib = LibraryService(self.store_path)
        lib.add_book("B1", "Algorithms", "Cormen", "CS", total_copies=1)
        num_students = 15
        for i in range(1, num_students + 1):
            lib.register_student(f"S{i:02d}", f"Student {i}", "CSE", borrowing_limit=3, priority=(i % 3) + 1)

        barrier = threading.Barrier(num_students)

        def attempt_request(idx: int) -> dict:
            barrier.wait(timeout=5)
            return lib.request_book(f"S{idx:02d}", "B1")

        with ThreadPoolExecutor(max_workers=num_students) as pool:
            results = list(pool.map(attempt_request, range(1, num_students + 1)))

        allocated = [r for r in results if r["status"] == STATUS_ALLOCATED]
        waiting = [r for r in results if r["status"] == STATUS_WAITING]

        self.assertEqual(len(allocated), 1)
        self.assertEqual(len(waiting), num_students - 1)

        book = lib.get_book("B1")
        self.assertEqual(book["available_copies"], 0)
        self.assertEqual(book["request_count"], num_students)

        active = lib.get_active_allocations(book_id="B1")
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["student_id"], allocated[0]["request"]["student_id"])

        wl = lib.get_waiting_list("B1")
        self.assertEqual(len(wl), num_students - 1)
        self.assertEqual([w["position"] for w in wl], list(range(1, num_students)))

    def test_concurrent_book_requests_and_returns_invariants(self) -> None:
        lib = LibraryService(self.store_path)
        lib.add_book("B1", "Algorithms", "Cormen", "CS", total_copies=2)
        lib.add_book("B2", "Systems", "Silberschatz", "CS", total_copies=2)
        for i in range(1, 13):
            lib.register_student(f"S{i:02d}", f"Student {i}", "CSE", borrowing_limit=4, priority=(i % 3) + 1)

        errors: list[Exception] = []

        def worker(idx: int) -> None:
            sid = f"S{((idx % 12) + 1):02d}"
            bid = "B1" if idx % 2 == 0 else "B2"
            try:
                res = lib.request_book(sid, bid)
                if res["status"] == STATUS_ALLOCATED:
                    try:
                        lib.return_book(sid, bid)
                    except NotFoundError:
                        pass
            except Exception as exc:
                # Expected domain errors (DuplicateError / BorrowingLimitError) are fine;
                # unexpected runtime/JSON/OS errors are captured.
                if type(exc).__name__ not in {"DuplicateError", "BorrowingLimitError", "NotFoundError"}:
                    errors.append(exc)

        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(worker, range(40)))

        self.assertEqual(errors, [])

        for bid in ("B1", "B2"):
            book = lib.get_book(bid)
            active = lib.get_active_allocations(book_id=bid)
            self.assertGreaterEqual(book["available_copies"], 0)
            self.assertLessEqual(book["available_copies"], book["total_copies"])
            self.assertEqual(
                book["available_copies"] + len(active),
                book["total_copies"],
            )
            # No duplicate active allocations for the same student on a book
            active_students = [a["student_id"] for a in active]
            self.assertEqual(len(active_students), len(set(active_students)))

        # JSON persistence must be valid and reload cleanly
        raw = json.loads(self.store_path.read_text(encoding="utf-8"))
        self.assertIn("books", raw)
        reopened = LibraryService(self.store_path)
        self.assertEqual(len(reopened.list_books()), 2)

    def test_concurrent_undo_operations(self) -> None:
        lib = LibraryService(self.store_path)
        lib.add_book("B1", "Algorithms", "Cormen", "CS", total_copies=10)
        for i in range(1, 11):
            lib.register_student(f"S{i:02d}", f"Student {i}", "CSE")
            lib.request_book(f"S{i:02d}", "B1")

        self.assertEqual(lib.get_book("B1")["available_copies"], 0)

        barrier = threading.Barrier(14)

        def do_undo(_: int) -> str:
            barrier.wait(timeout=5)
            try:
                lib.undo_last_transaction()
                return "UNDONE"
            except EmptyUndoStackError:
                return "EMPTY"

        with ThreadPoolExecutor(max_workers=14) as pool:
            outcomes = list(pool.map(do_undo, range(14)))

        self.assertEqual(outcomes.count("UNDONE"), 10)
        self.assertEqual(outcomes.count("EMPTY"), 4)
        self.assertEqual(lib.get_book("B1")["available_copies"], 10)
        self.assertEqual(lib.get_active_allocations(), [])

    def test_concurrent_simulations_analytics_and_live_mutations(self) -> None:
        lib = LibraryService(self.store_path)
        sim = SimulationService(library_service=lib)
        analytics = AnalyticsService(library_service=lib)

        lib.add_book("B1", "Live Book 1", "Author", "CS", total_copies=3)
        lib.add_book("B2", "Live Book 2", "Author", "CS", total_copies=2)
        for i in range(1, 9):
            lib.register_student(f"S{i:02d}", f"Student {i}", "CSE", borrowing_limit=5)

        errors: list[Exception] = []
        analytics_snapshots: list[dict] = []

        def mutate_library(step: int) -> None:
            try:
                sid = f"S{((step % 8) + 1):02d}"
                bid = "B1" if step % 2 == 0 else "B2"
                res = lib.request_book(sid, bid)
                if res["status"] == STATUS_ALLOCATED and step % 3 == 0:
                    lib.return_book(sid, bid)
            except Exception as exc:
                if type(exc).__name__ not in {"DuplicateError", "BorrowingLimitError", "NotFoundError"}:
                    errors.append(exc)

        def run_simulations(idx: int) -> None:
            try:
                if idx % 2 == 0:
                    sim.run_comparison(
                        scenario_config={
                            "num_students": 8,
                            "num_books": 4,
                            "copies_per_book": 1,
                            "num_requests": 25,
                            "duration": 20,
                            "seed": 100 + idx,
                        },
                        save_history=True,
                    )
                else:
                    sim.run_single_simulation(
                        policy=POLICY_FAIRNESS,
                        scenario_config={
                            "num_students": 8,
                            "num_books": 4,
                            "copies_per_book": 2,
                            "num_requests": 20,
                            "duration": 20,
                            "seed": 200 + idx,
                        },
                        save_history=True,
                    )
                sim.list_scenarios()
                sim.list_simulation_history()
            except Exception as exc:
                errors.append(exc)

        def read_analytics(_: int) -> None:
            try:
                snap = analytics.get_dashboard_analytics()
                analytics_snapshots.append(snap)
            except Exception as exc:
                errors.append(exc)

        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = []
            for i in range(18):
                futures.append(pool.submit(mutate_library, i))
            for i in range(4):
                futures.append(pool.submit(run_simulations, i))
            for i in range(10):
                futures.append(pool.submit(read_analytics, i))
            for f in futures:
                f.result()

        self.assertEqual(errors, [])

        # Every analytics snapshot must be internally consistent
        for snap in analytics_snapshots:
            s = snap["summary"]
            self.assertEqual(s["total_copies"], s["available_copies"] + s["issued_copies"])

        # Live books must NOT be wiped by simulation operations
        self.assertEqual(len(lib.list_books()), 2)
        self.assertEqual(len(sim.list_simulation_history()), 4)
        self.assertEqual(len(sim.list_scenarios()), 4)

        # Persisted JSON must be valid and match in-memory counts after restart
        reopened = LibraryService(self.store_path)
        self.assertEqual(len(reopened.list_books()), 2)
        self.assertEqual(len(reopened.list_students()), 8)
        self.assertEqual(len(reopened.get_simulation_records()), 4)

    def test_concurrent_demo_seeding_via_flask_api(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        barrier = threading.Barrier(8)

        def call_seed(_: int) -> tuple[int, dict]:
            client = self._login_admin(app)
            barrier.wait(timeout=5)
            resp = client.post("/api/system/seed-demo")
            return resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(call_seed, range(8)))

        for status_code, payload in responses:
            self.assertEqual(status_code, 200)
            self.assertTrue(payload["ok"])

        seeded_true = [p for _, p in responses if p["data"]["seeded"] is True]
        seeded_false = [p for _, p in responses if p["data"]["seeded"] is False]
        self.assertEqual(len(seeded_true), 1)
        self.assertEqual(len(seeded_false), 7)

        dash = self._login_admin(app).get("/api/dashboard").get_json()["data"]["summary"]
        self.assertEqual(dash["total_books"], 6)
        self.assertEqual(dash["registered_students"], 6)

    def test_nested_service_calls_and_reentrant_locking(self) -> None:
        lib = LibraryService(self.store_path)
        sim = SimulationService(library_service=lib)
        analytics = AnalyticsService(library_service=lib)

        # Explicitly hold state_lock while executing nested LibraryService,
        # SimulationService, and AnalyticsService calls on the same thread.
        with lib.state_lock:
            lib.add_book("B1", "DSA", "Cormen", "CS", total_copies=1)
            lib.register_student("S1", "Aarav", "CSE")
            lib.request_book("S1", "B1")
            lib.set_policy(POLICY_FIFO)
            scn = sim.create_scenario(num_students=4, num_books=2, num_requests=6, duration=10, seed=7)
            snap = analytics.get_dashboard_analytics()
            self.assertEqual(snap["summary"]["issued_copies"], 1)
            self.assertEqual(scn["seed"], 7)

    def test_concurrent_transactions_endpoint_snapshot_consistency(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        setup_client = self._login_admin(app)
        setup_client.post(
            "/api/books",
            json={
                "book_id": "B1",
                "title": "Algorithms",
                "author": "Cormen",
                "category": "CS",
                "total_copies": 20,
            },
        )
        for i in range(1, 13):
            setup_client.post(
                "/api/students",
                json={
                    "student_id": f"S{i:02d}",
                    "name": f"Student {i}",
                    "department": "CSE",
                    "borrowing_limit": 5,
                    "priority": 2,
                },
            )

        errors: list[str] = []
        snapshots: list[dict] = []
        barrier = threading.Barrier(12)

        def worker(idx: int) -> None:
            client = self._login_admin(app)
            barrier.wait(timeout=5)
            if idx % 3 == 0:
                sid = f"S{((idx % 12) + 1):02d}"
                client.post("/api/requests", json={"student_id": sid, "book_id": "B1"})
            elif idx % 3 == 1:
                client.post("/api/transactions/undo")
            else:
                for _ in range(4):
                    resp = client.get("/api/transactions")
                    if resp.status_code != 200:
                        errors.append(f"HTTP {resp.status_code}")
                        continue
                    snapshots.append(resp.get_json()["data"])

        with ThreadPoolExecutor(max_workers=12) as pool:
            list(pool.map(worker, range(12)))

        self.assertEqual(errors, [])
        self.assertGreater(len(snapshots), 0)
        for snap in snapshots:
            txs = snap["transactions"]
            self.assertEqual(snap["count"], len(txs))
            self.assertEqual(snap["undo_available"], snap["undo_stack_size"] > 0)
            issue_count = sum(1 for tx in txs if tx["type"] == "ISSUE")
            undo_count = sum(1 for tx in txs if tx["type"] == "UNDO")
            self.assertEqual(snap["undo_stack_size"], issue_count - undo_count)
            if snap["undo_stack_size"] > 0:
                self.assertIsNotNone(snap["next_undo"])
                tx_ids = {tx["tx_id"] for tx in txs}
                self.assertIn(snap["next_undo"]["tx_id"], tx_ids)
            else:
                self.assertIsNone(snap["next_undo"])

    def test_concurrent_request_enrichment_consistency(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        setup_client = self._login_admin(app)
        setup_client.post(
            "/api/books",
            json={
                "book_id": "B1",
                "title": "Algorithms",
                "author": "Cormen",
                "category": "CS",
                "total_copies": 1,
            },
        )
        for i in range(1, 11):
            setup_client.post(
                "/api/students",
                json={
                    "student_id": f"S{i:02d}",
                    "name": f"Student {i}",
                    "department": "CSE",
                    "borrowing_limit": 3,
                    "priority": 2,
                },
            )
        # S01 holds the sole copy initially; concurrent requests and returns race
        setup_client.post("/api/requests", json={"student_id": "S01", "book_id": "B1"})

        barrier = threading.Barrier(10)

        def worker(idx: int) -> tuple[str, int, dict]:
            client = self._login_admin(app)
            barrier.wait(timeout=5)
            if idx == 0:
                resp = client.post("/api/returns", json={"student_id": "S01", "book_id": "B1"})
                return "RETURN", resp.status_code, resp.get_json()
            sid = f"S{(idx + 1):02d}"
            resp = client.post("/api/requests", json={"student_id": sid, "book_id": "B1"})
            return "REQUEST", resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=10) as pool:
            outcomes = list(pool.map(worker, range(10)))

        for kind, status_code, payload in outcomes:
            self.assertEqual(status_code, 200 if kind == "RETURN" else 201)
            self.assertTrue(payload["ok"])
            if kind == "REQUEST":
                data = payload["data"]
                req = data["request"]
                self.assertEqual(req["book_title"], "Algorithms")
                self.assertEqual(req["status"], data["status"])
                self.assertEqual(req["waiting_position"], data["waiting_position"])
                if data["status"] == STATUS_WAITING:
                    self.assertIsInstance(data["waiting_position"], int)
                    self.assertGreaterEqual(data["waiting_position"], 1)
                else:
                    self.assertIsNone(data["waiting_position"])

    def test_concurrent_student_registration_enrichment_consistency(self) -> None:
        app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        setup_client = self._login_admin(app)
        setup_client.post(
            "/api/books",
            json={
                "book_id": "B1",
                "title": "Algorithms",
                "author": "Cormen",
                "category": "CS",
                "total_copies": 20,
            },
        )

        barrier = threading.Barrier(16)

        def worker(idx: int) -> tuple[str, int, dict]:
            client = self._login_admin(app)
            barrier.wait(timeout=5)
            if idx < 8:
                sid = f"S{idx + 1:02d}"
                resp = client.post(
                    "/api/students",
                    json={
                        "student_id": sid,
                        "name": f"Student {idx + 1}",
                        "department": "CSE",
                        "borrowing_limit": 3,
                        "priority": 2,
                    },
                )
                return "REGISTER", resp.status_code, resp.get_json()
            sid = f"S{(idx - 8) + 1:02d}"
            resp = client.post("/api/requests", json={"student_id": sid, "book_id": "B1"})
            return "REQUEST", resp.status_code, resp.get_json()

        with ThreadPoolExecutor(max_workers=16) as pool:
            outcomes = list(pool.map(worker, range(16)))

        registered = [payload for kind, code, payload in outcomes if kind == "REGISTER" and code == 201]
        self.assertEqual(len(registered), 8)
        for payload in registered:
            student = payload["data"]["student"]
            self.assertEqual(student["borrowed_count"], 0)
            self.assertEqual(student["borrowed_books"], [])

    def test_invalid_scenario_does_not_advance_scenario_seq(self) -> None:
        lib = LibraryService(self.store_path)
        sim = SimulationService(library_service=lib)

        self.assertEqual(lib.meta.get("scenario_seq", 0), 0)

        with self.assertRaises(ValidationError):
            sim.create_scenario(save=True, arrival_pattern="invalid")
        with self.assertRaises(ValidationError):
            sim.create_scenario(save=True, num_students=1, num_books=0, num_requests=5)
        with self.assertRaises(ValidationError):
            sim.create_scenario(save=True, duration=0)

        self.assertEqual(lib.meta.get("scenario_seq", 0), 0)
        self.assertEqual(sim.list_scenarios(), [])

        scn1 = sim.create_scenario(
            save=True, num_students=4, num_books=2, num_requests=6, duration=10, seed=11
        )
        self.assertEqual(scn1["scenario_id"], "SCN-0001")
        self.assertEqual(lib.meta["scenario_seq"], 1)

        with self.assertRaises(ValidationError):
            sim.create_scenario(save=True, demand_distribution="invalid")
        self.assertEqual(lib.meta["scenario_seq"], 1)

        scn2 = sim.create_scenario(
            save=True, num_students=4, num_books=2, num_requests=6, duration=10, seed=12
        )
        self.assertEqual(scn2["scenario_id"], "SCN-0002")
        self.assertEqual(lib.meta["scenario_seq"], 2)
        self.assertEqual(len(sim.list_scenarios()), 2)

        # Standalone SimulationService should preserve the same behavior
        standalone_path = Path(self.temp_dir.name) / "standalone_sim.json"
        standalone_sim = SimulationService(store_path=standalone_path)
        with self.assertRaises(ValidationError):
            standalone_sim.create_scenario(save=True, arrival_pattern="invalid")
        scn_standalone = standalone_sim.create_scenario(
            save=True, num_students=4, num_books=2, num_requests=6, duration=10, seed=13
        )
        self.assertEqual(scn_standalone["scenario_id"], "SCN-0001")


if __name__ == "__main__":
    unittest.main()
