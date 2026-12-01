"""
Simulation History & Orchestration Service for LIBRARY FLOW.

Connects scenario generation, single-strategy simulation, multi-strategy
comparison, and JSON persistence via `JsonStore` / `LibraryService`.
"""

from __future__ import annotations

import copy
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from dsa.searching import linear_search_item
from persistence import DEFAULT_DATA_FILE, JsonStore
from services.constants import POLICY_FIFO, NotFoundError
from services.library_service import LibraryService
from services.simulation_engine import compare_strategies, run_strategy_simulation
from services.simulation_scenario import generate_scenario


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SimulationService:
    """High-level coordinator for reproducible scenarios, simulations, and history."""

    def __init__(
        self,
        store_path: str | Path = DEFAULT_DATA_FILE,
        library_service: Optional[LibraryService] = None,
    ) -> None:
        self._library = library_service
        self._store = library_service.store if library_service is not None else JsonStore(store_path)
        self._lock = (
            library_service.state_lock
            if library_service is not None
            else threading.RLock()
        )

    def _load_state(self) -> dict[str, Any]:
        return self._store.load()

    def _save_state(self, state: dict[str, Any]) -> None:
        self._store.save(state)

    def create_scenario(
        self,
        save: bool = True,
        **config: Any,
    ) -> dict[str, Any]:
        """Generate a reproducible scenario and optionally persist it."""
        with self._lock:
            if self._library is not None:
                seq = int(self._library.meta.get("scenario_seq", 0)) + 1
                scenario_id = config.pop("scenario_id", None) or f"SCN-{seq:04d}"
                scenario = generate_scenario(scenario_id=scenario_id, **config)
                self._library.meta["scenario_seq"] = seq
                if save:
                    self._library.scenarios.append(copy.deepcopy(scenario))
                    self._library.save()
                return scenario

            state = self._load_state()
            seq = int(state["meta"].get("scenario_seq", 0)) + 1
            scenario_id = config.pop("scenario_id", None) or f"SCN-{seq:04d}"
            scenario = generate_scenario(scenario_id=scenario_id, **config)
            state["meta"]["scenario_seq"] = seq
            if save:
                state["scenarios"].append(copy.deepcopy(scenario))
                self._save_state(state)
            return scenario

    def list_scenarios(self) -> list[dict[str, Any]]:
        """Return saved scenarios ordered newest first."""
        with self._lock:
            if self._library is not None:
                return [copy.deepcopy(s) for s in reversed(self._library.scenarios)]
            state = self._load_state()
            return [copy.deepcopy(s) for s in reversed(state["scenarios"])]

    def get_scenario(self, scenario_id: str) -> dict[str, Any]:
        """Locate a saved scenario by ID using manual Linear Search."""
        with self._lock:
            scenarios = (
                self._library.scenarios
                if self._library is not None
                else self._load_state()["scenarios"]
            )
            found = linear_search_item(
                scenarios, scenario_id, key=lambda s: s["scenario_id"]
            )
            if found is None:
                raise NotFoundError(f"Scenario '{scenario_id}' not found.")
            return copy.deepcopy(found)

    def _persist_simulation_record(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._library is not None:
                return self._library.save_simulation_record(record)

            state = self._load_state()
            seq = int(state["meta"].get("sim_seq", 0)) + 1
            state["meta"]["sim_seq"] = seq
            entry = {
                "sim_id": f"SIM-{seq:04d}",
                "created_at": _utc_now(),
                **record,
            }
            state["simulation_records"].append(entry)
            self._save_state(state)
            return dict(entry)

    def run_single_simulation(
        self,
        policy: str = POLICY_FIFO,
        scenario: Optional[dict[str, Any]] = None,
        scenario_config: Optional[dict[str, Any]] = None,
        save_history: bool = True,
    ) -> dict[str, Any]:
        """Run a single-strategy simulation and optionally save to simulation history."""
        active_scenario = (
            copy.deepcopy(scenario)
            if scenario is not None
            else self.create_scenario(save=save_history, **(scenario_config or {}))
        )
        # Execute isolated CPU simulation outside the shared lock
        result = run_strategy_simulation(active_scenario, policy=policy)
        payload = {
            "mode": "SINGLE",
            "scenario_id": active_scenario.get("scenario_id"),
            "seed": active_scenario.get("seed"),
            "scenario_config": active_scenario.get("config", {}),
            "strategy": policy,
            "result": result,
        }
        if save_history:
            saved = self._persist_simulation_record(payload)
            return saved
        return payload

    def run_comparison(
        self,
        scenario: Optional[dict[str, Any]] = None,
        scenario_config: Optional[dict[str, Any]] = None,
        save_history: bool = True,
    ) -> dict[str, Any]:
        """
        Run FIFO, PRIORITY, and FAIRNESS independently on the same scenario
        and optionally persist the comparison record.
        """
        active_scenario = (
            copy.deepcopy(scenario)
            if scenario is not None
            else self.create_scenario(save=save_history, **(scenario_config or {}))
        )
        # Execute isolated 3-strategy benchmark outside the shared lock
        comparison = compare_strategies(active_scenario)
        payload = {
            "mode": "COMPARISON",
            **comparison,
        }
        if save_history:
            return self._persist_simulation_record(payload)
        return payload

    def list_simulation_history(self) -> list[dict[str, Any]]:
        """Return saved simulation records ordered newest first."""
        with self._lock:
            if self._library is not None:
                return self._library.get_simulation_records()
            state = self._load_state()
            return [dict(r) for r in reversed(state["simulation_records"])]
