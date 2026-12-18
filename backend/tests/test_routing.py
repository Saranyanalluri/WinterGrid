import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from time import perf_counter

import pytest
from wintergrid.allocation import AllocationProblem
from wintergrid.allocation import run_baseline as allocate_baseline
from wintergrid.allocation.results import Method
from wintergrid.domain.common import DomainError
from wintergrid.domain.delivery import VolunteerAvailability
from wintergrid.domain.resources import Allocation
from wintergrid.routing import (
    BASELINES,
    DeliveryWindow,
    RoutingConfig,
    RoutingProblem,
    run_baseline,
    solve_routing,
    validate_routes,
)
from wintergrid.routing.plan import make_result, schedule_route
from wintergrid.routing.results import RoutingMethod, RoutingStatus, StopKind, UnassignedReason
from wintergrid.scenarios import Preset, Scenario, ScenarioConfig, generate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def scenario():
    return generate(Preset.SMALL, 42)


@pytest.fixture
def native_routing():
    pytest.importorskip("ortools.constraint_solver.pywrapcp", exc_type=ImportError)


def selected(scenario, index=0, center=0, quantity=1):
    demand = scenario.demands[index].request
    return Allocation(
        id=f"allocation-{index}-{center}",
        created_at=scenario.metadata.as_of,
        demand_id=demand.id,
        shelter_id=demand.shelter_id,
        resource_id=demand.resource_id,
        collection_center_id=scenario.centers[center].id,
        quantity=quantity,
    )


def with_available(scenario, count):
    volunteers = tuple(
        volunteer
        if i < count
        else volunteer.transition(
            VolunteerAvailability.UNAVAILABLE,
            at=scenario.metadata.as_of,
            expected_version=volunteer.version,
        )
        for i, volunteer in enumerate(scenario.volunteers)
    )
    return Scenario.model_validate({**scenario.model_dump(), "volunteers": volunteers})


def test_native_routing_multi_center_multi_resource_and_conservation(scenario, native_routing):
    source = AllocationProblem.from_scenario(scenario)
    plan = allocate_baseline(source, Method.NEAREST_FIRST).plan
    assert plan is not None
    problem = RoutingProblem.build(
        scenario, plan.allocations, RoutingConfig(time_limit_seconds=0.4)
    )
    for result in (
        solve_routing(problem),
        *(run_baseline(problem, method) for method in BASELINES),
    ):
        validate_routes(problem, result)
        assert result.status in {
            RoutingStatus.FEASIBLE,
            RoutingStatus.OPTIMAL,
            RoutingStatus.TIMEOUT,
        }
        assert result.unassigned_quantity == 0
        assert result.assigned_quantity == plan.demand_totals.allocated
        assert all(
            sum(assignment.quantity for assignment in row.assignments) == row.assigned_quantity
            for row in result.allocations
        )
        pickups = [
            stop for route in result.routes for stop in route.stops if stop.kind is StopKind.PICKUP
        ]
        assert {stop.site_id for stop in pickups} == {center.id for center in scenario.centers}
        assert {stop.resource_id for stop in pickups} == {"blanket", "winter-kit"}
        assert all(route.stops[-1].load_after_grams == 0 for route in result.routes)
    assert solve_routing(problem).solver_status.startswith("ROUTING_")


def test_capacity_boundary_and_split_allocation(native_routing):
    config = ScenarioConfig.model_validate(
        {"vehicle_capacity": {"min_grams": 1800, "max_grams": 1800}}
    )
    scenario = generate(Preset.SMALL, 42, config)
    source = selected(scenario, quantity=4)
    problem = RoutingProblem.build(scenario, (source,), RoutingConfig(time_limit_seconds=0.3))
    assert [job.quantity for job in problem.jobs] == [2, 2]
    split = RoutingProblem.build(scenario, (source,), problem.config, max_lot_quantity=1)
    assert [job.quantity for job in split.jobs] == [1, 1, 1, 1]
    assert split.allocations == problem.allocations
    split_result = run_baseline(split, RoutingMethod.FIFO)
    validate_routes(split, split_result)
    assert split_result.assigned_quantity == source.quantity
    for result in (
        solve_routing(problem),
        *(run_baseline(problem, method) for method in BASELINES),
    ):
        validate_routes(problem, result)
        assert result.assigned_quantity == 4
        assert all(
            max(stop.load_after_grams for stop in route.stops) == 1800 for route in result.routes
        )
    with pytest.raises(DomainError, match="load exceeds capacity"):
        schedule_route(
            problem,
            0,
            (
                (0, StopKind.PICKUP),
                (1, StopKind.PICKUP),
                (0, StopKind.DELIVERY),
                (1, StopKind.DELIVERY),
            ),
        )


def test_available_volunteers_only_and_no_available_reason(scenario):
    config = RoutingConfig()
    available = with_available(scenario, 1)
    problem = RoutingProblem.build(available, (selected(available),), config)
    result = run_baseline(problem, RoutingMethod.FIFO)
    assert [route.volunteer_id for route in result.routes] == [available.volunteers[0].id]
    bad_route = result.routes[0].model_copy(update={"volunteer_id": available.volunteers[1].id})
    with pytest.raises(DomainError, match="unavailable"):
        validate_routes(problem, result.model_copy(update={"routes": (bad_route,)}))

    unavailable = with_available(scenario, 0)
    problem = RoutingProblem.build(unavailable, (selected(unavailable),), config)
    result = solve_routing(problem)
    validate_routes(problem, result)
    assert result.unassigned_quantity == 1
    assert result.allocations[0].reason is UnassignedReason.NO_AVAILABLE_VOLUNTEER


def test_single_center_wait_and_hard_completion_window(scenario, native_routing):
    scenario = with_available(scenario, 1)
    allocation = selected(scenario)
    baseline = scenario.metadata.as_of
    opens = baseline + timedelta(hours=1)
    window = DeliveryWindow(
        demand_id=allocation.demand_id,
        opens_at=opens,
        closes_at=opens + timedelta(seconds=60),
    )
    problem = RoutingProblem.build(
        scenario, (allocation,), RoutingConfig(delivery_windows=(window,), time_limit_seconds=0.3)
    )
    for result in (
        solve_routing(problem),
        *(run_baseline(problem, method) for method in BASELINES),
    ):
        validate_routes(problem, result)
        (route,) = result.routes
        _, pickup, delivery, _ = route.stops
        assert pickup.site_id == allocation.collection_center_id
        assert pickup.kind is StopKind.PICKUP
        assert delivery.arrival_at < delivery.service_start_at == opens
        assert delivery.departure_at == window.closes_at


def test_impossible_deadline_reported_and_mandatory_plan_is_infeasible(scenario):
    allocation = selected(scenario)
    window = DeliveryWindow(
        demand_id=allocation.demand_id,
        opens_at=scenario.metadata.as_of,
        closes_at=scenario.metadata.as_of + timedelta(seconds=1),
    )
    optional = RoutingProblem.build(
        scenario, (allocation,), RoutingConfig(delivery_windows=(window,))
    )
    result = solve_routing(optional)
    assert result.unassigned_quantity == 1
    assert result.allocations[0].reason is UnassignedReason.TIME_WINDOW_UNREACHABLE
    strict = RoutingProblem.build(
        scenario, (allocation,), RoutingConfig(delivery_windows=(window,), require_all=True)
    )
    for result in (solve_routing(strict), *(run_baseline(strict, method) for method in BASELINES)):
        validate_routes(strict, result)
        assert result.status is RoutingStatus.INFEASIBLE
        assert not result.routes


def test_native_no_assignment_with_conflicting_required_windows(scenario, native_routing):
    scenario = with_available(scenario, 1)
    allocations = (selected(scenario, index=0), selected(scenario, index=1))
    travel = scenario.travel
    pickup = travel.site_ids.index(allocations[0].collection_center_id)
    delivery = travel.site_ids.index(allocations[0].shelter_id)
    travel_seconds = travel.duration_seconds[pickup][delivery]
    deadline = scenario.metadata.as_of + timedelta(seconds=travel_seconds + 120)
    windows = tuple(
        DeliveryWindow(
            demand_id=row.demand_id, opens_at=scenario.metadata.as_of, closes_at=deadline
        )
        for row in allocations
    )
    problem = RoutingProblem.build(
        scenario,
        allocations,
        RoutingConfig(
            require_all=True,
            delivery_windows=windows,
            time_limit_seconds=0.5,
        ),
    )
    assert len(problem.jobs) == 2
    result = solve_routing(problem)
    validate_routes(problem, result)
    assert (result.status, result.solver_status) in {
        (RoutingStatus.INFEASIBLE, "ROUTING_INFEASIBLE"),
        (RoutingStatus.FAILURE, "ROUTING_FAIL"),
    }
    assert not result.routes
    assert result.unassigned_quantity == 2


def test_insufficient_vehicle_capacity_is_reported():
    scenario = generate(Preset.INSUFFICIENT_TRANSPORT, 42)
    allocation = selected(scenario, index=1)
    problem = RoutingProblem.build(scenario, (allocation,), RoutingConfig())
    assert not problem.jobs
    for result in (
        solve_routing(problem),
        *(run_baseline(problem, method) for method in BASELINES),
    ):
        validate_routes(problem, result)
        assert result.allocations[0].reason is UnassignedReason.UNIT_EXCEEDS_CAPACITY
        assert result.unassigned_quantity == allocation.quantity


def test_zero_allocations(scenario):
    problem = RoutingProblem.build(scenario, (), RoutingConfig())
    result = solve_routing(problem)
    validate_routes(problem, result)
    assert result.status is RoutingStatus.OPTIMAL
    assert not result.routes and result.assigned_quantity == result.unassigned_quantity == 0


def test_isolated_shelter_has_round_trip_distance():
    scenario = generate(Preset.ISOLATED_SHELTER, 42)
    index = next(
        i
        for i, row in enumerate(scenario.demands)
        if row.request.shelter_id == scenario.isolated_shelter_id
    )
    problem = RoutingProblem.build(scenario, (selected(scenario, index=index),), RoutingConfig())
    result = run_baseline(problem, RoutingMethod.NEAREST_NEIGHBOR)
    validate_routes(problem, result)
    assert result.distance_metres >= 50_000


def test_duplicate_precedence_payload_and_quantity_validation(scenario):
    problem = RoutingProblem.build(scenario, (selected(scenario),), RoutingConfig())
    with pytest.raises(DomainError, match="earlier pickup"):
        schedule_route(problem, 0, ((0, StopKind.DELIVERY), (0, StopKind.PICKUP)))
    pair = ((0, StopKind.PICKUP), (0, StopKind.DELIVERY))
    with pytest.raises(DomainError, match="duplicate delivery assignment"):
        make_result(
            problem,
            RoutingMethod.FIFO,
            RoutingStatus.FEASIBLE,
            (pair, pair),
            started_at=perf_counter(),
        )
    result = run_baseline(problem, RoutingMethod.FIFO)
    (route,) = result.routes
    pickup = route.stops[1].model_copy(update={"quantity": 2})
    bad_route = route.model_copy(update={"stops": (route.stops[0], pickup, *route.stops[2:])})
    with pytest.raises(DomainError, match="quantities"):
        validate_routes(problem, result.model_copy(update={"routes": (bad_route,)}))
    with pytest.raises(DomainError, match="conserve"):
        validate_routes(problem, result.model_copy(update={"unassigned_quantity": 1}))
    with pytest.raises(DomainError, match="outstanding demand"):
        RoutingProblem.build(scenario, (selected(scenario, quantity=1000),), RoutingConfig())


def test_timeout_reports_unassigned_or_retains_validated_seed(
    scenario, monkeypatch, native_routing
):
    allocation = selected(scenario)
    expired = RoutingProblem.build(scenario, (allocation,), RoutingConfig(time_limit_seconds=0))
    empty = solve_routing(expired)
    validate_routes(expired, empty)
    assert empty.status is RoutingStatus.TIMEOUT
    assert empty.allocations[0].reason is UnassignedReason.TIMEOUT
    assert empty.unassigned_quantity == 1
    problem = RoutingProblem.build(scenario, (allocation,), RoutingConfig(time_limit_seconds=0.1))
    initial = perf_counter()
    ticks = iter((initial, initial + 1))
    monkeypatch.setattr("wintergrid.routing.solver.perf_counter", lambda: next(ticks))
    retained = solve_routing(problem)
    validate_routes(problem, retained)
    assert retained.status is RoutingStatus.TIMEOUT
    assert retained.assigned_quantity == 1
    assert "retained" in retained.message.lower()


def test_native_objective_retains_higher_urgency_when_a_single_lot_fits(scenario, native_routing):
    scenario = with_available(scenario, 1)
    allocations = (selected(scenario, index=0), selected(scenario, index=1))
    first, second = scenario.demands[:2]
    urgency_type = type(first.urgency)
    changed = tuple(
        row.model_copy(update={"urgency": urgency_type.LOW if i == 0 else urgency_type.CRITICAL})
        if i < 2
        else row
        for i, row in enumerate(scenario.demands)
    )
    # Use fixture windows tied to explicit test timestamps; keep the source P1 quantities intact.
    urgency_windows = {window.level: window.deadline_minutes for window in scenario.config.urgency}
    demands = tuple(
        row.model_copy(
            update={
                "delivery_deadline": row.request.created_at
                + timedelta(minutes=urgency_windows[row.urgency])
            }
        )
        for row in changed
    )
    scenario = Scenario.model_validate({**scenario.model_dump(), "demands": demands})
    assert first.request.shelter_id == second.request.shelter_id
    travel = scenario.travel
    depot = travel.site_ids.index(allocations[0].collection_center_id)
    shelter = travel.site_ids.index(allocations[0].shelter_id)
    deadline = scenario.metadata.as_of + timedelta(
        seconds=travel.duration_seconds[depot][shelter] + 120
    )
    windows = tuple(
        DeliveryWindow(
            demand_id=row.demand_id, opens_at=scenario.metadata.as_of, closes_at=deadline
        )
        for row in allocations
    )
    problem = RoutingProblem.build(
        scenario, allocations, RoutingConfig(delivery_windows=windows, time_limit_seconds=0.5)
    )
    result = solve_routing(problem)
    validate_routes(problem, result)
    assert result.assigned_quantity == result.unassigned_quantity == 1
    assert result.urgency_weighted_unassigned == 1
    assert result.allocations[1].assigned_quantity == 1


def test_cli_allocates_routes_compares_and_reuses_export(tmp_path, native_routing):
    destination = tmp_path / "routing.json"
    source = ROOT / "datasets" / "demo-small.json"
    cli = [sys.executable, "scripts/dev.py"]
    first = subprocess.run(
        [
            *cli,
            "routing",
            "compare",
            str(source),
            "--time-limit",
            "0.3",
            "--output",
            str(destination),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert not first.stderr
    report = json.loads(destination.read_bytes())
    assert [row["method"] for row in report["results"]] == list(RoutingMethod)
    assert report["distance_method"] == "haversine"
    imported = tmp_path / "allocation.json"
    imported.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "scenario": report["scenario"],
                "results": [report["allocation"]],
            }
        ),
        encoding="utf-8",
    )
    second = subprocess.run(
        [
            *cli,
            "routing",
            "solve",
            str(source),
            "--allocations",
            str(imported),
            "--time-limit",
            "0.3",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    reused = json.loads(second.stdout)
    assert reused["allocation"] == report["allocation"]
    assert (
        reused["results"][0]["assigned_quantity"]
        == report["allocation"]["plan"]["demand_totals"]["allocated"]
    )
