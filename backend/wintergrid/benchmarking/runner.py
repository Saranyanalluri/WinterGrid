"""Run the frozen P13 planning and disruption comparisons."""

import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from itertools import pairwise
from time import perf_counter
from uuid import uuid4

from wintergrid import allocation, routing
from wintergrid.allocation.problem import URGENCY_WEIGHT
from wintergrid.domain.events import DemandChanged, DemandChangedPayload
from wintergrid.inventory import InventoryService, Transition, TransitionKind
from wintergrid.inventory.dynamo import DynamoRepository
from wintergrid.inventory.repository import MAX_ACTIONS, Write
from wintergrid.inventory.settings import DynamoSettings
from wintergrid.replanning.benchmark import load_fixture, verify_inventory
from wintergrid.replanning.models import (
    Mode,
    PlanningRequested,
    TravelChanged,
    TravelLeg,
    VolunteerUnavailable,
)
from wintergrid.replanning.service import ReplanningService
from wintergrid.scenarios import Preset, generate
from wintergrid.scenarios.schema import CapacityRange, ScenarioConfig, Urgency, UrgencyWindow

from .metrics import audit_publication, coverage


def configs(protocol, seed):
    return (
        allocation.SolverConfig(time_limit_seconds=protocol["allocation_seconds"], seed=seed),
        routing.RoutingConfig(
            time_limit_seconds=protocol["routing_seconds"],
            shift_seconds=protocol["routing_shift_seconds"],
            service_seconds=protocol["service_seconds"],
        ),
    )


def make_scenario(protocol, name, seed):
    profile = protocol["workloads"][name]
    config = (
        ScenarioConfig(
            urgency=(
                UrgencyWindow(
                    level=Urgency.CRITICAL, deadline_minutes=protocol["critical_deadline_minutes"]
                ),
            )
        )
        if name == "critical-demand"
        else None
    )
    if "capacity_grams" in profile:
        low, high = profile["capacity_grams"]
        config = ScenarioConfig(vehicle_capacity=CapacityRange(min_grams=low, max_grams=high))
    scenario = generate(Preset(profile["preset"]), seed, config)
    if (len(scenario.shelters), len(scenario.centers), len(scenario.volunteers)) != (
        profile["shelters"],
        profile["centers"],
        profile["volunteers"],
    ):
        raise ValueError("scenario differs from frozen protocol")
    return scenario


def signature(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def transport_metrics(scenario, problem, result):
    routing.validate_routes(problem, result)
    allocations = {item.id: item for item in problem.allocations}
    quantities = Counter()
    reasons = Counter()
    for item in result.allocations:
        quantities[allocations[item.allocation_id].demand_id] += item.assigned_quantity
        if item.reason and item.unassigned_quantity:
            reasons[item.reason.value] += item.unassigned_quantity
    available = sum(row.balance.available for row in scenario.inventory)
    return {
        **coverage(scenario.demands, quantities),
        "travel_metres": result.distance_metres,
        "capacity_violations": 0,
        "deadline_violations": 0,
        "inventory_conserved": True,
        "initial_available": available,
        "projected_available_after_dispatch": available - result.assigned_quantity,
        "projected_dispatched": result.assigned_quantity,
        "routing_status": result.status.value,
        "routing_native_status": result.solver_status,
        "routing_seconds": result.runtime_seconds,
        "unassigned_reasons": dict(reasons),
        "routing_lots": len(problem.jobs),
        "single_eligible_vehicle_lots": sum(
            len(job.eligible_vehicles) == 1 for job in problem.jobs
        ),
        "route_count": len(result.routes),
        "routes_sha256": signature([row.model_dump(mode="json") for row in result.routes]),
        "validated": True,
    }


def failure(row, error, started):
    return {
        **row,
        "disposition": "error",
        "validated": False,
        "message": f"{type(error).__name__}: {error}",
        "wall_seconds": perf_counter() - started,
    }


def compare_planning(protocol, name, seed):
    scenario = make_scenario(protocol, name, seed)
    solver_cfg, routing_cfg = configs(protocol, seed)
    stock = allocation.AllocationProblem.from_scenario(scenario)
    common = {
        "comparison": "end-to-end",
        "workload": name,
        "seed": seed,
        "input_sha256": signature(scenario.model_dump(mode="json")),
    }
    allocation_for_diagnostic = None
    for index, method in enumerate(protocol["planning_methods"]):
        row = {**common, "method": method}
        started = perf_counter()
        try:
            engine = method == "wintergrid"
            allocated = (
                allocation.optimize(stock, solver_cfg)
                if engine
                else allocation.run_baseline(stock, allocation.BASELINES[index])
            )
            row.update(
                allocation_status=allocated.status.value,
                allocation_seconds=allocated.elapsed_seconds,
                allocation_stages=[stage.model_dump(mode="json") for stage in allocated.stages],
                allocation_optimality_proven=allocated.optimality_proven,
            )
            if allocated.plan is None:
                yield {
                    **row,
                    "disposition": "no_allocation_plan",
                    "validated": None,
                    "message": allocated.message,
                    "wall_seconds": perf_counter() - started,
                }
                continue
            allocations = allocated.plan.allocations
            allocation.validate_solution(stock, allocations)
            problem = routing.RoutingProblem.build(scenario, allocations, routing_cfg)
            result = (
                routing.solve_routing(problem)
                if engine
                else routing.run_baseline(problem, routing.BASELINES[index])
            )
            no_route_plan = result.status.value in {"INFEASIBLE", "FAILURE"} or (
                result.status.value == "TIMEOUT" and not result.routes
            )
            yield {
                **row,
                **transport_metrics(scenario, problem, result),
                "disposition": "no_routing_solution" if no_route_plan else "evaluated",
                "allocation_weighted_unmet": allocated.plan.objectives.urgency_weighted_unmet,
                "allocated_quantity": allocated.plan.demand_totals.allocated,
                "allocation_distance_unit_metres": (
                    allocated.plan.objectives.allocation_distance_unit_metres
                ),
                "message": result.message,
                "wall_seconds": perf_counter() - started,
            }
            if engine:
                allocation_for_diagnostic = allocations
        except Exception as exc:
            yield failure(row, exc, started)
    if name in protocol["transport_diagnostics"]:
        yield from compare_lots(protocol, scenario, routing_cfg, common, allocation_for_diagnostic)


def compare_lots(protocol, scenario, config, common, allocations):
    for method in protocol["transport_methods"]:
        started = perf_counter()
        row = {**common, "comparison": "fixed-allocations", "method": method}
        if allocations is None:
            yield {
                **row,
                "disposition": "no_shared_allocation",
                "validated": None,
                "wall_seconds": perf_counter() - started,
            }
            continue
        try:
            constraints = (
                config.model_copy(update={"require_all": True})
                if method == "require-all-diagnostic"
                else config
            )
            limit = protocol["split_lot_quantity"] if method == "split-lot-sensitivity" else None
            problem = routing.RoutingProblem.build(
                scenario,
                allocations,
                constraints,
                max_lot_quantity=limit,
            )
            method_map = dict(
                zip(("fifo", "nearest-first", "urgency-first"), routing.BASELINES, strict=True)
            )
            result = (
                routing.run_baseline(problem, method_map[method])
                if method in method_map
                else routing.solve_routing(problem)
            )
            yield {
                **row,
                **transport_metrics(scenario, problem, result),
                "shared_allocation_sha256": signature(
                    [a.model_dump(mode="json") for a in allocations]
                ),
                "disposition": "evaluated"
                if result.routes or result.status.value == "OPTIMAL"
                else "no_routing_solution",
                "wall_seconds": perf_counter() - started,
            }
        except Exception as exc:
            yield failure(row, exc, started)


def repository():
    settings = DynamoSettings.from_env()
    if settings.mode != "local":
        raise ValueError("P13 requires DynamoDB Local")
    repo = DynamoRepository(replace(settings, table=f"wintergrid-p13-{uuid4().hex}"))
    repo.initialize_local_table()
    return repo


def planner(repo, scenario, alloc, route):
    return ReplanningService(repo, scenario, "p13", allocation_config=alloc, routing_config=route)


def initial_state(repo, scenario, service, protocol):
    load_fixture(repo, scenario)
    service.initialize()
    ranked = sorted(
        scenario.demands,
        key=lambda row: (-URGENCY_WEIGHT[row.urgency], row.delivery_deadline, row.request.id),
    )
    chosen = {}
    for row in ranked:
        if row.request.outstanding_quantity:
            chosen.setdefault(row.request.shelter_id, row.request.id)
    result = service.process(
        PlanningRequested(
            event_id="seed-plan",
            aggregate_id="p13",
            aggregate_version=1,
            schema_version=1,
            correlation_id="p13",
            timestamp=scenario.metadata.as_of,
            payload=tuple(chosen.values())[: protocol["initial_target_demands"]],
        )
    )
    head, published = service.snapshot()
    bookings = [(entry, booking) for entry in published.routes for booking in entry.bookings]
    if len(bookings) < 2:
        return result, None
    inventory = InventoryService(repo)
    protected = {}
    for index, (entry, booking) in enumerate(bookings[:2]):
        actions = (
            (TransitionKind.COLLECT, TransitionKind.DELIVER)
            if index == 0
            else (TransitionKind.COLLECT,)
        )
        for action in actions:
            batch = inventory.batch(booking.batch_id)
            inventory.execute(
                Transition(
                    kind=action,
                    operation_id=f"seed-{index}-{action.value}",
                    at=head.as_of,
                    batch_id=batch.id,
                    expected_batch_version=batch.version,
                )
            )
        protected[booking.batch_id] = (booking, inventory.batch(booking.batch_id).status, entry)
    audit_publication(repo, scenario, head, published, protected, published, service.routing_config)
    verify_inventory(repo)
    return result, (head, published, protected, bookings)


def disruptions(scenario, initial, protocol):
    head, _, _, bookings = initial
    carrying, _ = bookings[1]
    route, booking = bookings[-1]
    leg = next(
        (a.site_id, b.site_id) for a, b in pairwise(route.route.stops) if a.site_id != b.site_id
    )
    demand = next(
        row.request for row in scenario.demands if row.request.id == booking.allocation.demand_id
    )
    increase = protocol["demand_increase_units"]
    common = dict(timestamp=head.as_of, schema_version=1, correlation_id="p13", aggregate_version=1)
    return {
        "volunteer-withdrawal": VolunteerUnavailable(
            event_id="crew-withdrawal",
            aggregate_id=carrying.route.volunteer_id,
            payload="unavailable",
            **common,
        ),
        "road-closure": TravelChanged(
            event_id="road-closure",
            aggregate_id="road-p13",
            payload=TravelLeg(
                origin=leg[0],
                destination=leg[1],
                closed=True,
            ),
            **common,
        ),
        "demand-increase": DemandChanged(
            event_id="demand-increase",
            aggregate_id=demand.id,
            payload=DemandChangedPayload(
                shelter_id=demand.shelter_id,
                resource_id=demand.resource_id,
                requested_quantity=demand.requested_quantity + increase,
                outstanding_quantity=demand.outstanding_quantity + increase,
            ),
            **common,
        ),
    }


def compare_replanning(protocol, workload, seed):
    scenario = make_scenario(protocol, workload, seed)
    alloc, route = configs(protocol, seed)
    common = {"comparison": "disruption", "workload": workload, "seed": seed}
    source = repository()
    started = perf_counter()
    try:
        setup, state = initial_state(
            source, scenario, planner(source, scenario, alloc, route), protocol
        )
        records = sorted(source.scan(""), key=lambda row: row.key)
        initial_hash = signature([(row.key, row.version, row.payload) for row in records])
        setup_report = setup.model_dump(mode="json")
        init_seconds = perf_counter() - started
        setup_error = None
    except Exception as exc:
        setup_error = failure(common, exc, started)
        state = None
    finally:
        source.client.delete_table(TableName=source.table)
    if state is None:
        for disruption in protocol["events"]:
            for mode in protocol["strategies"]:
                row = {
                    **common,
                    "event": disruption,
                    "method": mode,
                    "disposition": "initial_setup_failed",
                }
                yield (
                    {**row, **setup_error}
                    if setup_error
                    else {
                        **row,
                        "initial_result": setup_report,
                        "validated": None,
                        "setup_seconds": init_seconds,
                    }
                )
        return
    _, original, protected, _ = state
    events = disruptions(scenario, state, protocol)
    for disruption in protocol["events"]:
        event = events[disruption]
        for strategy in protocol["strategies"]:
            row = {
                **common,
                "event": disruption,
                "method": strategy,
                "input_sha256": initial_hash,
                "trigger": event.model_dump(mode="json"),
                "initial_result": setup_report,
                "setup_seconds": init_seconds,
            }
            repo = repository()
            started = perf_counter()
            try:
                for offset in range(0, len(records), MAX_ACTIONS):
                    repo.commit(
                        tuple(Write(item, None) for item in records[offset : offset + MAX_ACTIONS])
                    )
                if sorted(repo.scan(""), key=lambda item: item.key) != records:
                    raise ValueError("strategy did not receive byte-identical initial records")
                service = planner(repo, scenario, alloc, route)
                started = perf_counter()
                result = service.process(
                    event, mode=Mode(strategy), expected_plan_version=original.version
                )
                elapsed = perf_counter() - started
                head, current = service.snapshot()
                checked = audit_publication(
                    repo, scenario, head, current, protected, original, route
                )
                if (
                    checked["urgency_weighted_unmet"],
                    checked["covered"],
                    checked["travel_metres"],
                ) != (
                    result.after.weighted_unmet,
                    result.after.covered,
                    result.after.travel_metres,
                ):
                    raise ValueError("replayed measures disagree with persisted replanning result")
                inventory = verify_inventory(repo)
                if checked["capacity_violations"] or checked["deadline_violations"]:
                    raise ValueError(f"hard constraints failed independent replay: {checked}")
                if result.atomic_actions is not None and result.atomic_actions > MAX_ACTIONS:
                    disposition = "atomic_limit"
                elif strategy == "static":
                    disposition = "static"
                else:
                    disposition = "published" if current.version > original.version else "retained"
                yield {
                    **row,
                    **checked,
                    "disposition": disposition,
                    "validated": True,
                    "inventory": inventory,
                    "inventory_conserved": inventory["consistent"],
                    "wall_seconds": elapsed,
                    "replan_prepare_seconds": result.runtime_seconds,
                    "assignment_changes": result.assignment_changes,
                    "replan_status": result.status.value,
                    "allocation_status": result.allocation_status,
                    "routing_status": result.routing_status,
                    "atomic_actions": result.atomic_actions,
                    "message": result.explanation,
                    "replan": result.model_dump(mode="json"),
                }
            except Exception as exc:
                yield failure(row, exc, started)
            finally:
                repo.client.delete_table(TableName=repo.table)
