import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from itertools import product
from pathlib import Path

import pytest
from pydantic import ValidationError
from wintergrid.allocation import (
    BASELINES,
    AllocationProblem,
    SolverConfig,
    SolverUnavailable,
    optimize,
    run_baseline,
    validate_solution,
)
from wintergrid.allocation.problem import Distance
from wintergrid.allocation.results import Explanation, Method, Status
from wintergrid.domain.common import DomainError
from wintergrid.domain.inventory import Inventory
from wintergrid.domain.resources import Allocation, ResourceDemand
from wintergrid.scenarios import Preset, generate
from wintergrid.scenarios.schema import PrioritizedDemand, Urgency

NOW = datetime(2026, 12, 17, 6, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[2]


def problem(
    demand_rows: tuple[tuple[int, Urgency, str], ...],
    stock_rows: tuple[tuple[str, str, int], ...],
    distances: dict[tuple[str, str], int] | None = None,
) -> AllocationProblem:
    demands = tuple(
        PrioritizedDemand(
            request=ResourceDemand(
                id=f"demand-{i}",
                shelter_id=f"shelter-{i}",
                resource_id=resource,
                requested_quantity=quantity,
                created_at=NOW,
                updated_at=NOW,
            ),
            urgency=urgency,
            delivery_deadline=NOW + timedelta(hours=2),
        )
        for i, (quantity, urgency, resource) in enumerate(demand_rows)
    )
    inventory = tuple(
        Inventory(
            id=f"stock-{i}",
            collection_center_id=center,
            resource_id=resource,
            received_quantity=quantity,
            created_at=NOW,
            updated_at=NOW,
        )
        for i, (center, resource, quantity) in enumerate(stock_rows)
    )
    if distances is None:
        distances = {
            (center, item.request.shelter_id): 100
            for center, _, _ in stock_rows
            for item in demands
        }
    return AllocationProblem(
        as_of=NOW,
        demands=demands,
        inventory=inventory,
        distances=tuple(
            Distance(collection_center_id=center, shelter_id=shelter, metres=metres)
            for (center, shelter), metres in distances.items()
        ),
    )


def allocation(i=0, center="center-a", quantity=1, **overrides) -> Allocation:
    values = {
        "id": f"test-{center}-{i}",
        "demand_id": f"demand-{i}",
        "shelter_id": f"shelter-{i}",
        "resource_id": "blanket",
        "collection_center_id": center,
        "quantity": quantity,
        "created_at": NOW,
    }
    return Allocation.model_validate({**values, **overrides})


@pytest.fixture
def native_cp_sat():
    pytest.importorskip("ortools.sat.python.cp_model", exc_type=ImportError)


@pytest.mark.parametrize(
    "preset",
    [
        Preset.SMALL,
        Preset.MEDIUM,
        Preset.LARGE,
        Preset.CRITICAL_SHORTAGE,
        Preset.SATISFIABLE,
        Preset.ISOLATED_SHELTER,
        Preset.VOLUNTEER_CANCELLATION,
    ],
)
def test_seeded_baselines_validate_and_repeat(preset):
    source = AllocationProblem.from_scenario(generate(preset, 42))
    for method in BASELINES:
        result = run_baseline(source, method)
        assert result.status is Status.FEASIBLE
        assert not result.optimality_proven
        assert result.plan == run_baseline(source, method).plan
        validate_solution(source, result.plan.allocations)
        if preset is Preset.SATISFIABLE:
            assert result.plan.demand_totals.unmet == 0
        if preset is Preset.CRITICAL_SHORTAGE:
            assert result.plan.demand_totals.unmet > 0
        assert (
            sum(row.allocated for row in result.plan.inventory)
            == result.plan.demand_totals.allocated
        )
        assert (
            sum(row.unmet for row in result.plan.coverage_by_resource.values())
            == result.plan.demand_totals.unmet
        )
        if preset is Preset.ISOLATED_SHELTER:
            assert result.plan.objectives.allocation_distance_unit_metres > 0


def test_baselines_have_distinct_priority_and_distance_rules():
    source = problem(
        ((2, Urgency.LOW, "blanket"), (2, Urgency.CRITICAL, "blanket")),
        (("center-a", "blanket", 1), ("center-b", "blanket", 1)),
        {
            ("center-a", "shelter-0"): 20,
            ("center-a", "shelter-1"): 10,
            ("center-b", "shelter-0"): 1,
            ("center-b", "shelter-1"): 30,
        },
    )
    fifo, nearest, urgent = (run_baseline(source, method).plan for method in BASELINES)
    assert [row.allocated for row in fifo.demand] == [2, 0]
    assert [row.allocated for row in nearest.demand] == [1, 1]
    assert [row.allocated for row in urgent.demand] == [0, 2]
    assert nearest.objectives.allocation_distance_unit_metres == 11
    assert urgent.objectives.urgency_weighted_unmet == 2


@pytest.mark.parametrize(("demand", "stock"), [(0, 5), (5, 0), (0, 0)])
def test_zero_inventory_and_demand(demand, stock):
    source = problem(((demand, Urgency.NORMAL, "blanket"),), (("center-a", "blanket", stock),))
    for method in BASELINES:
        plan = run_baseline(source, method).plan
        assert plan.allocations == ()
        assert plan.demand_totals.unmet == demand
        assert plan.demand[0].explanation is (
            Explanation.NO_STOCK if demand else Explanation.NO_DEMAND
        )


def test_compatibility_and_missing_distance_are_hard_constraints():
    source = problem(
        ((3, Urgency.NORMAL, "blanket"), (3, Urgency.HIGH, "kit")),
        (("center-a", "kit", 10), ("center-b", "blanket", 10)),
        {("center-a", "shelter-0"): 1, ("center-b", "shelter-1"): 1},
    )
    for method in BASELINES:
        assert run_baseline(source, method).plan.allocations == ()
    with pytest.raises(DomainError, match="compatible"):
        validate_solution(source, (allocation(),))
    with pytest.raises(DomainError, match="distance"):
        validate_solution(source, (allocation(center="center-b"),))


def test_reserved_and_unreserved_commitments_are_excluded_once():
    original = problem(
        (
            (10, Urgency.HIGH, "blanket"),
            (10, Urgency.NORMAL, "blanket"),
            (10, Urgency.LOW, "blanket"),
        ),
        (("center-a", "blanket", 10),),
    )
    demand_rows = list(original.demands)
    for index, quantity in enumerate((2, 3)):
        item = demand_rows[index]
        committed = item.request.allocate(
            allocation(index, quantity=quantity), expected_version=1, at=NOW
        )
        demand_rows[index] = PrioritizedDemand(
            request=committed,
            urgency=item.urgency,
            delivery_deadline=item.delivery_deadline,
        )
    ledger = original.inventory[0].reserve(
        "reserved",
        demand_rows[0].request,
        "test-center-a-0",
        expected_version=1,
        expected_demand_version=2,
        at=NOW,
    )
    source = AllocationProblem(
        as_of=NOW, inventory=(ledger,), demands=tuple(demand_rows), distances=original.distances
    )
    plan = run_baseline(source, Method.URGENCY_FIRST).plan
    row = plan.inventory[0]
    assert (
        row.available,
        row.reserved,
        row.unreserved_committed,
        row.allocatable,
        row.allocated,
    ) == (8, 2, 3, 5, 5)
    assert plan.demand_totals.outstanding == 25
    with pytest.raises(DomainError, match="available inventory"):
        validate_solution(source, (allocation(2, quantity=6),))


def test_independent_validation_rejects_invalid_candidates():
    source = problem(
        ((2, Urgency.NORMAL, "blanket"), (5, Urgency.HIGH, "blanket")),
        (("center-a", "blanket", 3), ("center-b", "blanket", 5)),
    )
    for invalid, message in (
        ((allocation(quantity=3),), "outstanding demand"),
        ((allocation(1, quantity=4),), "available inventory"),
        ((allocation(resource_id="kit"),), "does not match"),
        ((allocation(shelter_id="unknown"),), "does not match"),
        ((allocation(), allocation(id="another")), "duplicate"),
        ((allocation(), allocation(center="center-b", quantity=2)), "outstanding demand"),
        ((allocation(quantity=2), allocation(1, quantity=2)), "available inventory"),
        ((allocation(created_at=NOW + timedelta(minutes=1)),), "timestamp"),
    ):
        with pytest.raises(DomainError, match=message):
            validate_solution(source, invalid)
    for quantity in (0, -1, 1.5, True):
        with pytest.raises(ValidationError):
            allocation(quantity=quantity)


def test_cli_exports_comparable_validated_results():
    path = ROOT / "datasets" / "demo-small.json"
    command = subprocess.run(
        [sys.executable, "scripts/dev.py", "allocation", "compare", str(path), "--time-limit", "0"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    payload = json.loads(command.stdout)
    assert [entry["method"] for entry in payload["results"][-3:]] == list(BASELINES)
    source = AllocationProblem.from_scenario(generate(Preset.SMALL, 42))
    for entry in payload["results"][-3:]:
        validate_solution(
            source, tuple(Allocation.model_validate(row) for row in entry["plan"]["allocations"])
        )
    if payload["solver_error"]:
        assert command.returncode == 2
        assert len(payload["results"]) == 3
    else:
        assert command.returncode == 1
        assert payload["results"][0]["status"] == "UNKNOWN"
        assert payload["results"][0]["plan"] is None


def test_missing_dependency_is_explicit(monkeypatch):
    monkeypatch.setitem(sys.modules, "ortools.sat.python.cp_model", None)
    source = problem((), ())
    with pytest.raises(SolverUnavailable, match="OR-Tools CP-SAT is unavailable"):
        optimize(source)


@pytest.fixture
def tiny_optimum():
    feasible = []
    distances = (7, 2, 5, 3, 9, 2)
    for quantities in product(range(3), range(3), range(3), range(4), range(4), range(3)):
        if sum(quantities[:3]) > 2 or sum(quantities[3:]) > 3:
            continue
        a, b, c = (quantities[i] + quantities[i + 3] for i in range(3))
        if a > 4 or b > 4 or c > 2:
            continue
        feasible.append(
            (
                4 * (4 - a) + 4 * (4 - b) + 2 * (2 - c),
                -min(2500 * a, 2500 * b),
                sum(q * d for q, d in zip(quantities, distances, strict=True)),
                sum(i * q for i, q in enumerate(quantities, start=1)),
            )
        )
    return min(feasible)


def test_tiny_reference_objective_by_exhaustive_enumeration(tiny_optimum):
    assert tiny_optimum == (16, -5000, 13, 16)


def test_tiny_cp_sat_optimum_matches_exhaustive_enumeration(native_cp_sat, tiny_optimum):
    source = problem(
        (
            (4, Urgency.HIGH, "blanket"),
            (4, Urgency.HIGH, "blanket"),
            (2, Urgency.NORMAL, "blanket"),
        ),
        (("center-a", "blanket", 2), ("center-b", "blanket", 3)),
        {
            ("center-a", "shelter-0"): 7,
            ("center-a", "shelter-1"): 2,
            ("center-a", "shelter-2"): 5,
            ("center-b", "shelter-0"): 3,
            ("center-b", "shelter-1"): 9,
            ("center-b", "shelter-2"): 2,
        },
    )
    result = optimize(source, SolverConfig(time_limit_seconds=10, seed=9))
    assert result.status is Status.OPTIMAL and result.optimality_proven
    assert len(result.stages) == 4
    objectives = result.plan.objectives
    assert (
        objectives.urgency_weighted_unmet,
        -objectives.fairness_min_coverage_bps_sum,
        objectives.allocation_distance_unit_metres,
        objectives.canonical_arc_rank_cost,
    ) == tiny_optimum
    assert sorted(row.allocated for row in result.plan.demand[:2]) == [2, 3]
    assert result.plan.demand[2].allocated == 0
    assert optimize(source, SolverConfig(time_limit_seconds=10, seed=9)).plan == result.plan


@pytest.mark.parametrize(
    "preset",
    [
        Preset.SMALL,
        Preset.MEDIUM,
        Preset.LARGE,
        Preset.SATISFIABLE,
        Preset.CRITICAL_SHORTAGE,
        Preset.ISOLATED_SHELTER,
    ],
)
def test_cp_sat_scenarios_are_valid_when_a_plan_is_found(native_cp_sat, preset):
    source = AllocationProblem.from_scenario(generate(preset, 42))
    result = optimize(source, SolverConfig(time_limit_seconds=3.0, seed=42))
    assert result.status in {Status.OPTIMAL, Status.FEASIBLE, Status.UNKNOWN}
    if result.plan is not None:
        validate_solution(source, result.plan.allocations)
        if preset is Preset.CRITICAL_SHORTAGE:
            assert result.plan.demand_totals.unmet > 0
    if preset in {Preset.SMALL, Preset.SATISFIABLE}:
        assert result.plan is not None
        assert result.plan.demand_totals.unmet == 0


def test_cp_sat_zero_edges_and_integer_model_invalid(native_cp_sat):
    source = problem(
        ((0, Urgency.LOW, "blanket"), (5, Urgency.HIGH, "kit")),
        (("center-a", "kit", 0),),
    )
    result = optimize(source)
    assert result.status is Status.OPTIMAL
    assert result.plan.allocations == ()
    assert result.plan.demand_totals.unmet == 5
    huge = problem(((2**62, Urgency.HIGH, "blanket"),), (("center-a", "blanket", 1),))
    invalid = optimize(huge)
    assert invalid.status is Status.MODEL_INVALID
    assert invalid.plan is None


def test_timeout_retains_only_an_actual_solver_incumbent(native_cp_sat, monkeypatch):
    source = problem(((2, Urgency.HIGH, "blanket"),), (("center-a", "blanket", 1),))
    no_solution = optimize(source, SolverConfig(time_limit_seconds=0))
    assert no_solution.status is Status.UNKNOWN
    assert no_solution.plan is None
    clock = iter((0.0, 0.0, 5.0, 5.0))
    monkeypatch.setattr("wintergrid.allocation.solver.perf_counter", lambda: next(clock))
    stopped = optimize(source)
    assert stopped.status is Status.UNKNOWN
    assert not stopped.optimality_proven
    assert stopped.stages[0].status is Status.OPTIMAL
    assert stopped.stages[1].status is Status.UNKNOWN
    assert stopped.plan.demand_totals.allocated == 1
    validate_solution(source, stopped.plan.allocations)
