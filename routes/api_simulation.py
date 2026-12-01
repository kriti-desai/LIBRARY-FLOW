"""REST API routes for Batch Simulation and Algorithm Comparison."""

from __future__ import annotations

from flask import Blueprint

from dsa.searching import linear_search_item
from routes.helpers import (
    get_simulation,
    parse_int_field,
    parse_json_body,
    success_response,
)
from services.constants import POLICY_FIFO, NotFoundError
from services.simulation_scenario import VALID_ARRIVAL_PATTERNS, VALID_DEMAND_DISTRIBUTIONS

simulation_bp = Blueprint("api_simulation", __name__, url_prefix="/api/simulation")


def _extract_scenario_config(body: dict) -> dict:
    copies = parse_int_field(body, "copies_per_book", default=2)
    min_borrow = parse_int_field(body, "min_borrow_duration", default=4)
    max_borrow = parse_int_field(body, "max_borrow_duration", default=8)
    borrow_duration = [min_borrow, max_borrow]
    if (
        "borrow_duration" in body
        and body["borrow_duration"] is not None
        and body["borrow_duration"] != ""
    ):
        borrow_duration = body["borrow_duration"]

    arrival_pattern = str(body.get("arrival_pattern", "front_loaded")).strip()
    demand_distribution = str(body.get("demand_distribution", "skewed")).strip()
    if arrival_pattern not in VALID_ARRIVAL_PATTERNS:
        arrival_pattern = str(body.get("arrival_pattern", "front_loaded"))
    if demand_distribution not in VALID_DEMAND_DISTRIBUTIONS:
        demand_distribution = str(body.get("demand_distribution", "skewed"))

    return {
        "num_students": parse_int_field(body, "num_students", default=12),
        "num_books": parse_int_field(body, "num_books", default=6),
        "copies_per_book": copies,
        "num_requests": parse_int_field(body, "num_requests", default=40),
        "duration": parse_int_field(body, "duration", default=40),
        "arrival_pattern": arrival_pattern,
        "demand_distribution": demand_distribution,
        "borrow_duration": borrow_duration,
        "borrowing_limit": parse_int_field(body, "borrowing_limit", default=4),
        "seed": parse_int_field(body, "seed", default=42),
    }


@simulation_bp.post("/scenarios")
def generate_scenario_route():
    sim = get_simulation()
    body = parse_json_body()
    config = _extract_scenario_config(body)
    scenario = sim.create_scenario(save=True, **config)
    return success_response(
        {"scenario": scenario},
        status_code=201,
        message=f"Scenario {scenario['scenario_id']} generated and saved.",
    )


@simulation_bp.get("/scenarios")
def list_scenarios_route():
    sim = get_simulation()
    scenarios = sim.list_scenarios()
    return success_response({"scenarios": scenarios, "count": len(scenarios)})


@simulation_bp.post("/run")
def run_simulation_route():
    sim = get_simulation()
    body = parse_json_body()
    policy = str(body.get("policy", POLICY_FIFO)).strip().upper()
    scenario_id = body.get("scenario_id")

    if scenario_id:
        scenario = sim.get_scenario(str(scenario_id).strip())
        record = sim.run_single_simulation(policy=policy, scenario=scenario, save_history=True)
    else:
        config = _extract_scenario_config(body)
        record = sim.run_single_simulation(
            policy=policy, scenario_config=config, save_history=True
        )
    return success_response(
        {"simulation": record},
        status_code=201,
        message=f"Simulation completed using {policy} policy.",
    )


@simulation_bp.post("/compare")
def compare_strategies_route():
    sim = get_simulation()
    body = parse_json_body()
    scenario_id = body.get("scenario_id")

    if scenario_id:
        scenario = sim.get_scenario(str(scenario_id).strip())
        record = sim.run_comparison(scenario=scenario, save_history=True)
    else:
        config = _extract_scenario_config(body)
        record = sim.run_comparison(scenario_config=config, save_history=True)

    return success_response(
        {"comparison": record},
        status_code=201,
        message="Strategy comparison (FIFO vs PRIORITY vs FAIRNESS) completed.",
    )


@simulation_bp.get("/history")
def simulation_history_route():
    sim = get_simulation()
    history = sim.list_simulation_history()
    return success_response({"history": history, "count": len(history)})


@simulation_bp.get("/history/<sim_id>")
def simulation_detail_route(sim_id: str):
    sim = get_simulation()
    history = sim.list_simulation_history()
    found = linear_search_item(history, sim_id.strip(), key=lambda r: r.get("sim_id"))
    if found is None:
        raise NotFoundError(f"Simulation record '{sim_id}' not found.")
    return success_response({"simulation": found})
