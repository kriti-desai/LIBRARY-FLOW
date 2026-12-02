"""Comprehensive Phase 3 tests for the Simulation Engine and Strategy Comparison."""

import copy
import tempfile
import unittest
from pathlib import Path

from services import (
    POLICY_FAIRNESS,
    POLICY_FIFO,
    POLICY_PRIORITY,
    LibraryService,
    SimulationService,
    ValidationError,
    compare_strategies,
    generate_scenario,
    run_strategy_simulation,
)


class TestSimulationEnginePhase3(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "sim_data.json"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ------------------------------------------------------------------
    # 1. Reproducible Scenario Generator & Demand/Arrival Distributions
    # ------------------------------------------------------------------
    def test_reproducible_scenario_generation(self) -> None:
        scn1 = generate_scenario(
            num_students=10,
            num_books=5,
            copies_per_book=2,
            num_requests=30,
            duration=30,
            arrival_pattern="front_loaded",
            demand_distribution="skewed",
            borrow_duration=(3, 7),
            seed=1234,
        )
        scn2 = generate_scenario(
            num_students=10,
            num_books=5,
            copies_per_book=2,
            num_requests=30,
            duration=30,
            arrival_pattern="front_loaded",
            demand_distribution="skewed",
            borrow_duration=(3, 7),
            seed=1234,
        )
        scn_diff = generate_scenario(
            num_students=10,
            num_books=5,
            copies_per_book=2,
            num_requests=30,
            duration=30,
            arrival_pattern="front_loaded",
            demand_distribution="skewed",
            borrow_duration=(3, 7),
            seed=5678,
        )

        self.assertEqual(scn1["books"], scn2["books"])
        self.assertEqual(scn1["students"], scn2["students"])
        self.assertEqual(scn1["requests"], scn2["requests"])
        self.assertNotEqual(scn1["requests"], scn_diff["requests"])

        # Requests must be sorted chronologically
        ticks = [r["arrival_tick"] for r in scn1["requests"]]
        self.assertEqual(ticks, sorted(ticks))

    def test_demand_distributions_and_arrival_patterns(self) -> None:
        for arrival in ("uniform", "burst", "front_loaded"):
            for demand in ("skewed", "uniform", "tiered"):
                scn = generate_scenario(
                    num_students=8,
                    num_books=6,
                    copies_per_book=(1, 3),
                    num_requests=40,
                    duration=40,
                    arrival_pattern=arrival,
                    demand_distribution=demand,
                    seed=99,
                )
                self.assertEqual(len(scn["books"]), 6)
                self.assertEqual(len(scn["students"]), 8)
                self.assertEqual(len(scn["requests"]), 40)
                for b in scn["books"]:
                    self.assertGreaterEqual(b["total_copies"], 1)
                    self.assertLessEqual(b["total_copies"], 3)

        # Skewed demand concentrates more requests on the top book than the last
        skewed = generate_scenario(
            num_students=20,
            num_books=6,
            num_requests=200,
            demand_distribution="skewed",
            seed=7,
        )
        counts = {}
        for req in skewed["requests"]:
            counts[req["book_id"]] = counts.get(req["book_id"], 0) + 1
        self.assertGreater(counts.get("SIM-B001", 0), counts.get("SIM-B006", 0))

        with self.assertRaises(ValidationError):
            generate_scenario(arrival_pattern="invalid")
        with self.assertRaises(ValidationError):
            generate_scenario(demand_distribution="invalid")

    # ------------------------------------------------------------------
    # 2. Exact Waiting-Time, Utilization & Strategy Behavior Tests
    # ------------------------------------------------------------------
    def test_exact_waiting_times_fifo_vs_priority(self) -> None:
        # Hand-crafted deterministic scenario with 1 copy, 3 students, duration 15
        scenario = {
            "scenario_id": "SCN-EXACT",
            "seed": 1,
            "config": {"duration": 15},
            "books": [
                {"book_id": "B1", "title": "Algorithms", "total_copies": 1}
            ],
            "students": [
                {"student_id": "S1", "name": "Holder", "department": "CSE", "borrowing_limit": 3, "priority": 3},
                {"student_id": "S2", "name": "EarlyLow", "department": "CSE", "borrowing_limit": 3, "priority": 3},
                {"student_id": "S3", "name": "LaterHigh", "department": "CSE", "borrowing_limit": 3, "priority": 1},
            ],
            "requests": [
                {"req_seq": 1, "arrival_tick": 1, "student_id": "S1", "book_id": "B1", "borrow_duration": 5},
                {"req_seq": 2, "arrival_tick": 2, "student_id": "S2", "book_id": "B1", "borrow_duration": 5},
                {"req_seq": 3, "arrival_tick": 3, "student_id": "S3", "book_id": "B1", "borrow_duration": 5},
            ],
        }

        # FIFO: S1 at tick 1..6 (wait 0), S2 at tick 6..11 (wait 4), S3 at tick 11..16 (wait 8)
        fifo_res = run_strategy_simulation(scenario, POLICY_FIFO)
        fm = fifo_res["metrics"]
        self.assertEqual(fm["requests_served"], 3)
        self.assertEqual(fm["requests_waiting"], 0)
        self.assertEqual(fm["max_waiting_time"], 8)
        self.assertAlmostEqual(fm["average_waiting_time"], 4.0)
        self.assertAlmostEqual(fm["average_allocation_delay"], 4.0)
        self.assertEqual(fm["allocation_count_by_book"]["B1"], 3)

        # PRIORITY: S1 at tick 1..6 (wait 0), S3 at tick 6..11 (wait 3), S2 at tick 11..16 (wait 9)
        prio_res = run_strategy_simulation(scenario, POLICY_PRIORITY)
        pm = prio_res["metrics"]
        self.assertEqual(pm["requests_served"], 3)
        self.assertEqual(pm["requests_waiting"], 0)
        self.assertEqual(pm["max_waiting_time"], 9)
        self.assertAlmostEqual(pm["average_waiting_time"], 4.0)

        # Verify reallocation order in timeline
        fifo_reallocs = [
            e["reallocated_to"] for e in fifo_res["timeline"] if e["event"] == "RETURN"
        ]
        prio_reallocs = [
            e["reallocated_to"] for e in prio_res["timeline"] if e["event"] == "RETURN"
        ]
        self.assertEqual(fifo_reallocs, ["S2", "S3"])
        self.assertEqual(prio_reallocs, ["S3", "S2"])

    def test_fairness_prevents_starvation_compared_to_strict_priority(self) -> None:
        # S2 (priority 3) arrives early and waits while multiple S3/S4 (priority 1)
        # arrive later. Strict PRIORITY serves S3, S4 first; FAIRNESS ages S2 ahead!
        scenario = {
            "scenario_id": "SCN-STARVE",
            "seed": 2,
            "config": {"duration": 20},
            "books": [{"book_id": "B1", "title": "OS", "total_copies": 1}],
            "students": [
                {"student_id": "S1", "name": "Holder", "department": "CSE", "borrowing_limit": 3, "priority": 3},
                {"student_id": "S2", "name": "WaitingLow", "department": "CSE", "borrowing_limit": 3, "priority": 3},
                {"student_id": "S3", "name": "LateHigh1", "department": "CSE", "borrowing_limit": 3, "priority": 1},
                {"student_id": "S4", "name": "LateHigh2", "department": "CSE", "borrowing_limit": 3, "priority": 1},
            ],
            "requests": [
                {"req_seq": 1, "arrival_tick": 1, "student_id": "S1", "book_id": "B1", "borrow_duration": 10},
                {"req_seq": 2, "arrival_tick": 2, "student_id": "S2", "book_id": "B1", "borrow_duration": 5},
                # S3 arrives at tick 9: at tick 11 (return), S2 has waited 9 ticks
                # (score 3 - 0.5*9 = -1.5) vs S3 waited 2 ticks (1 - 0.5*2 = 0.0)
                {"req_seq": 3, "arrival_tick": 9, "student_id": "S3", "book_id": "B1", "borrow_duration": 5},
                {"req_seq": 4, "arrival_tick": 10, "student_id": "S4", "book_id": "B1", "borrow_duration": 5},
            ],
        }

        prio_res = run_strategy_simulation(scenario, POLICY_PRIORITY)
        fair_res = run_strategy_simulation(scenario, POLICY_FAIRNESS)

        prio_first_realloc = next(
            e["reallocated_to"] for e in prio_res["timeline"] if e["event"] == "RETURN"
        )
        fair_first_realloc = next(
            e["reallocated_to"] for e in fair_res["timeline"] if e["event"] == "RETURN"
        )
        self.assertEqual(prio_first_realloc, "S3")
        self.assertEqual(fair_first_realloc, "S2")

        # Under FAIRNESS, S2 is served and max wait drops drastically
        self.assertLess(
            fair_res["metrics"]["max_waiting_time"],
            prio_res["metrics"]["max_waiting_time"],
        )
        self.assertGreater(
            fair_res["metrics"]["fairness"]["jain_fairness_index"],
            prio_res["metrics"]["fairness"]["jain_fairness_index"],
        )

    def test_utilization_calculation_and_still_waiting_wait_time(self) -> None:
        # 1 copy borrowed at tick 1 for 20 ticks across duration 10 => 100% utilization
        # S2 requests at tick 4 => waits 10 - 4 = 6 ticks at simulation end
        scenario = {
            "scenario_id": "SCN-UTIL",
            "seed": 3,
            "config": {"duration": 10},
            "books": [{"book_id": "B1", "title": "Networks", "total_copies": 1}],
            "students": [
                {"student_id": "S1", "name": "A", "department": "CSE", "borrowing_limit": 2, "priority": 2},
                {"student_id": "S2", "name": "B", "department": "ECE", "borrowing_limit": 2, "priority": 1},
            ],
            "requests": [
                {"req_seq": 1, "arrival_tick": 1, "student_id": "S1", "book_id": "B1", "borrow_duration": 20},
                {"req_seq": 2, "arrival_tick": 4, "student_id": "S2", "book_id": "B1", "borrow_duration": 5},
            ],
        }
        res = run_strategy_simulation(scenario, POLICY_FIFO)
        m = res["metrics"]
        self.assertAlmostEqual(m["book_utilization"], 1.0)
        self.assertAlmostEqual(m["book_utilization_pct"], 100.0)
        self.assertEqual(m["requests_served"], 1)
        self.assertEqual(m["requests_waiting"], 1)
        self.assertEqual(m["max_waiting_time"], 6)
        self.assertAlmostEqual(m["average_waiting_time"], 3.0)
        self.assertAlmostEqual(m["average_allocation_delay"], 0.0)

    # ------------------------------------------------------------------
    # 3. Empty & Large Scenario Tests + Strategy Isolation
    # ------------------------------------------------------------------
    def test_empty_scenario(self) -> None:
        empty_scn = generate_scenario(
            num_students=0, num_books=0, num_requests=0, duration=10, seed=1
        )
        comp = compare_strategies(empty_scn)
        for policy in (POLICY_FIFO, POLICY_PRIORITY, POLICY_FAIRNESS):
            m = comp["strategies"][policy]["metrics"]
            self.assertEqual(m["total_requests"], 0)
            self.assertEqual(m["requests_served"], 0)
            self.assertEqual(m["requests_waiting"], 0)
            self.assertEqual(m["average_waiting_time"], 0.0)
            self.assertEqual(m["max_waiting_time"], 0)
            self.assertEqual(m["book_utilization"], 0.0)
            self.assertEqual(m["fairness"]["jain_fairness_index"], 1.0)

    def test_large_scenario_and_identical_starting_conditions(self) -> None:
        large_scn = generate_scenario(
            num_students=50,
            num_books=12,
            copies_per_book=2,
            num_requests=350,
            duration=100,
            arrival_pattern="burst",
            demand_distribution="skewed",
            borrow_duration=(4, 10),
            seed=2026,
        )
        snapshot_before = copy.deepcopy(large_scn)
        comparison = compare_strategies(large_scn)

        # Scenario must remain completely unmodified after 3-strategy comparison
        self.assertEqual(large_scn, snapshot_before)
        self.assertEqual(len(comparison["comparison_table"]), 3)

        for policy in (POLICY_FIFO, POLICY_PRIORITY, POLICY_FAIRNESS):
            m = comparison["strategies"][policy]["metrics"]
            self.assertEqual(m["total_requests"], 350)
            self.assertEqual(
                m["requests_served"] + m["requests_waiting"],
                m["accepted_requests"],
            )
            self.assertEqual(
                m["accepted_requests"] + m["requests_rejected"],
                m["total_requests"],
            )
            self.assertGreaterEqual(m["book_utilization"], 0.0)
            self.assertLessEqual(m["book_utilization"], 1.0)
            self.assertGreaterEqual(m["fairness"]["jain_fairness_index"], 0.0)
            self.assertLessEqual(m["fairness"]["jain_fairness_index"], 1.0)

    # ------------------------------------------------------------------
    # 4. Simulation Persistence Integration Tests
    # ------------------------------------------------------------------
    def test_simulation_history_persistence_and_library_coexistence(self) -> None:
        lib = LibraryService(self.store_path)
        lib.add_book("B001", "Live Book", "Author", "CS", 2)
        lib.register_student("S001", "Live Student", "CSE")

        sim_svc = SimulationService(library_service=lib)
        comp_record = sim_svc.run_comparison(
            scenario_config={
                "num_students": 10,
                "num_books": 4,
                "copies_per_book": 1,
                "num_requests": 30,
                "duration": 25,
                "seed": 77,
            },
            save_history=True,
        )
        self.assertIn("sim_id", comp_record)
        self.assertEqual(comp_record["mode"], "COMPARISON")

        single_record = sim_svc.run_single_simulation(
            policy=POLICY_FAIRNESS,
            scenario=sim_svc.get_scenario(comp_record["scenario_id"]),
            save_history=True,
        )
        self.assertEqual(single_record["mode"], "SINGLE")

        # Reopen fresh SimulationService & LibraryService from disk
        reopened_lib = LibraryService(self.store_path)
        reopened_sim = SimulationService(store_path=self.store_path)

        # Live inventory & student untouched and persisted
        self.assertEqual(reopened_lib.get_book("B001")["title"], "Live Book")
        self.assertEqual(reopened_lib.get_student("S001")["name"], "Live Student")

        # Scenarios & simulation history persisted across restart
        scenarios = reopened_sim.list_scenarios()
        history = reopened_sim.list_simulation_history()
        self.assertEqual(len(scenarios), 1)
        self.assertEqual(scenarios[0]["scenario_id"], comp_record["scenario_id"])
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["mode"], "SINGLE")
        self.assertEqual(history[1]["mode"], "COMPARISON")

    # ------------------------------------------------------------------
    # 5. Simulation Horizon Validation & Boundary Tests
    # ------------------------------------------------------------------
    def _make_horizon_scenario(self, duration: int, arrival_ticks: list[int]) -> dict:
        return {
            "scenario_id": f"SCN-HORIZON-{duration}",
            "seed": 1,
            "config": {"duration": duration},
            "books": [{"book_id": "B1", "title": "Algorithms", "total_copies": 2}],
            "students": [
                {
                    "student_id": f"S{idx}",
                    "name": f"Student {idx}",
                    "department": "CSE",
                    "borrowing_limit": 3,
                    "priority": 2,
                }
                for idx in range(1, len(arrival_ticks) + 1)
            ],
            "requests": [
                {
                    "req_seq": idx,
                    "arrival_tick": tick,
                    "student_id": f"S{idx}",
                    "book_id": "B1",
                    "borrow_duration": 2,
                }
                for idx, tick in enumerate(arrival_ticks, start=1)
            ],
        }

    def test_out_of_horizon_arrival_ticks_are_rejected(self) -> None:
        duration = 5
        sim_svc = SimulationService(store_path=self.store_path)

        for bad_tick in (-3, 0, duration + 1):
            bad_scn = self._make_horizon_scenario(duration=duration, arrival_ticks=[1, bad_tick])
            with self.assertRaises(ValidationError):
                run_strategy_simulation(bad_scn, POLICY_FIFO)
            with self.assertRaises(ValidationError):
                compare_strategies(bad_scn)
            with self.assertRaises(ValidationError):
                sim_svc.run_single_simulation(policy=POLICY_FIFO, scenario=bad_scn, save_history=True)
            with self.assertRaises(ValidationError):
                sim_svc.run_comparison(scenario=bad_scn, save_history=True)

        # Invalid runs must not persist failed simulation history records
        self.assertEqual(sim_svc.list_simulation_history(), [])

    def test_horizon_boundary_arrival_ticks_are_accepted(self) -> None:
        duration = 5
        boundary_scn = self._make_horizon_scenario(duration=duration, arrival_ticks=[1, duration])

        comp = compare_strategies(boundary_scn)
        self.assertEqual(len(comp["comparison_table"]), 3)
        for policy in (POLICY_FIFO, POLICY_PRIORITY, POLICY_FAIRNESS):
            m = comp["strategies"][policy]["metrics"]
            self.assertEqual(m["total_requests"], 2)
            self.assertEqual(m["accepted_requests"], 2)
            self.assertEqual(m["requests_served"], 2)
            self.assertEqual(m["requests_rejected"], 0)
            self.assertEqual(m["average_waiting_time"], 0.0)


if __name__ == "__main__":
    unittest.main()
