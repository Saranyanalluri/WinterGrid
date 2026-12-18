"""Schedule and validate routed lots directly against the input snapshots."""

from collections import Counter, defaultdict
from datetime import timedelta
from time import perf_counter

from wintergrid.allocation.problem import URGENCY_WEIGHT
from wintergrid.domain.common import DomainError

from .model import RoutingProblem
from .results import (
    AllocationOutcome,
    AssignedQuantity,
    PlannedRoute,
    RouteStop,
    RoutingMethod,
    RoutingResult,
    RoutingStatus,
    StopKind,
    UnassignedReason,
)

Visit = tuple[int, StopKind]
Sequences = tuple[tuple[Visit, ...], ...]


def schedule_route(
    problem: RoutingProblem, vehicle_index: int, visits: tuple[Visit, ...]
) -> PlannedRoute:
    """Replay ordered stops, checking load, cargo ownership, and hard windows."""
    crew = problem.fleet[vehicle_index]
    capacity = crew.vehicle.capacity_grams
    travel = problem.scenario.travel
    baseline = problem.scenario.as_of
    site = crew.depot
    distance = ready = load = 0
    onboard = set()
    picked = set()
    stops = [
        RouteStop(
            kind=StopKind.START,
            site_id=travel.site_ids[site],
            arrival_at=baseline,
            service_start_at=baseline,
            departure_at=baseline,
            load_after_grams=0,
        )
    ]

    for job_index, kind in visits:
        job = problem.jobs[job_index]
        if vehicle_index not in job.eligible_vehicles:
            raise DomainError("vehicle or volunteer is ineligible for this lot")
        if kind is StopKind.PICKUP:
            if job_index in picked:
                raise DomainError("duplicate pickup")
            picked.add(job_index)
            onboard.add(job_index)
            location = job.pickup
            load += job.load
            if load > capacity:
                raise DomainError("vehicle load exceeds capacity")
        elif kind is StopKind.DELIVERY:
            if job_index not in onboard:
                raise DomainError("delivery requires its own earlier pickup on this vehicle")
            onboard.remove(job_index)
            location = job.delivery
            load -= job.load
        else:
            raise DomainError("only pickup and delivery visits are allowed inside a route")

        arrival = ready + travel.duration_seconds[site][location]
        service_start = max(arrival, job.opens) if kind is StopKind.DELIVERY else arrival
        ready = service_start + problem.config.service_seconds
        if kind is StopKind.DELIVERY and ready > job.closes:
            raise DomainError("delivery misses its hard time window")
        distance += travel.distance_metres[site][location]
        site = location
        stops.append(
            RouteStop(
                kind=kind,
                site_id=travel.site_ids[location],
                lot_id=job.id,
                allocation_id=job.allocation.id,
                resource_id=job.resource.id,
                unit=job.resource.unit,
                quantity=job.quantity,
                arrival_at=baseline + timedelta(seconds=arrival),
                service_start_at=baseline + timedelta(seconds=service_start),
                departure_at=baseline + timedelta(seconds=ready),
                load_after_grams=load,
            )
        )

    if onboard or load:
        raise DomainError("undelivered vehicle cargo at the end of a route")
    distance += travel.distance_metres[site][crew.depot]
    duration = ready + travel.duration_seconds[site][crew.depot]
    if duration > problem.config.shift_seconds:
        raise DomainError("route returns after the fleet shift")
    returned = baseline + timedelta(seconds=duration)
    stops.append(
        RouteStop(
            kind=StopKind.END,
            site_id=travel.site_ids[crew.depot],
            arrival_at=returned,
            service_start_at=returned,
            departure_at=returned,
            load_after_grams=0,
        )
    )
    return PlannedRoute(
        vehicle_id=crew.vehicle.id,
        volunteer_id=crew.volunteer.id,
        capacity_grams=capacity,
        stops=tuple(stops),
        distance_metres=distance,
        duration_seconds=duration,
    )


def _account(
    problem: RoutingProblem, routes: tuple[PlannedRoute, ...], status: RoutingStatus
) -> dict[str, object]:
    delivered: Counter[str] = Counter()
    by_crew: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    delivered_lots = set()
    for route in routes:
        for stop in route.stops:
            if stop.kind is StopKind.DELIVERY:
                if stop.lot_id in delivered_lots:
                    raise DomainError("duplicate delivery assignment")
                delivered_lots.add(stop.lot_id)
                delivered[stop.allocation_id] += stop.quantity
                by_crew[stop.allocation_id][route.vehicle_id, route.volunteer_id] += stop.quantity

    resources = {resource.id: resource for resource in problem.scenario.resources}
    weights = {item.request.id: URGENCY_WEIGHT[item.urgency] for item in problem.scenario.demands}
    outcomes = []
    weighted = 0
    for allocation in problem.allocations:
        assigned = delivered[allocation.id]
        unassigned = allocation.quantity - assigned
        if unassigned < 0:
            raise DomainError("route delivers more than was allocated")
        reason = None
        if unassigned:
            reason = problem.blocked.get(allocation.id) or {
                RoutingStatus.TIMEOUT: UnassignedReason.TIMEOUT,
                RoutingStatus.INFEASIBLE: UnassignedReason.INFEASIBLE,
                RoutingStatus.FAILURE: UnassignedReason.FAILURE,
            }.get(status, UnassignedReason.NOT_SELECTED)
        outcomes.append(
            AllocationOutcome(
                allocation_id=allocation.id,
                resource_id=allocation.resource_id,
                unit=resources[allocation.resource_id].unit,
                assigned_quantity=assigned,
                unassigned_quantity=unassigned,
                assignments=tuple(
                    AssignedQuantity(vehicle_id=vehicle, volunteer_id=volunteer, quantity=quantity)
                    for (vehicle, volunteer), quantity in sorted(by_crew[allocation.id].items())
                ),
                reason=reason,
            )
        )
        weighted += weights[allocation.demand_id] * unassigned
    return {
        "allocations": tuple(outcomes),
        "assigned_quantity": sum(delivered.values()),
        "unassigned_quantity": sum(item.unassigned_quantity for item in outcomes),
        "urgency_weighted_unassigned": weighted,
        "distance_metres": sum(route.distance_metres for route in routes),
        "duration_seconds": sum(route.duration_seconds for route in routes),
        "vehicles_used": len(routes),
    }


def validate_routes(problem: RoutingProblem, result: RoutingResult) -> None:
    """Verify report contents without using any solver or heuristic state."""
    vehicles = {crew.vehicle.id: i for i, crew in enumerate(problem.fleet)}
    job_positions = {job.id: i for i, job in enumerate(problem.jobs)}
    used_vehicles = set()
    used_volunteers = set()
    for route in result.routes:
        index = vehicles.get(route.vehicle_id)
        if index is None or problem.fleet[index].volunteer.id != route.volunteer_id:
            raise DomainError("route uses an unavailable or mismatched volunteer and vehicle")
        if route.vehicle_id in used_vehicles or route.volunteer_id in used_volunteers:
            raise DomainError("duplicate vehicle or volunteer assignment")
        used_vehicles.add(route.vehicle_id)
        used_volunteers.add(route.volunteer_id)
        visits = []
        for stop in route.stops[1:-1]:
            if stop.lot_id not in job_positions:
                raise DomainError("route references an unknown lot")
            visits.append((job_positions[stop.lot_id], stop.kind))
        if not visits:
            raise DomainError("empty vehicles must not appear as assigned routes")
        if schedule_route(problem, index, tuple(visits)) != route:
            raise DomainError("route stops, quantities, times, loads, or distances do not match")
    for name, expected in _account(problem, result.routes, result.status).items():
        if getattr(result, name) != expected:
            raise DomainError(f"route result does not conserve or reconcile {name}")
    if (
        problem.config.require_all
        and result.unassigned_quantity
        and (result.routes or result.status in {RoutingStatus.FEASIBLE, RoutingStatus.OPTIMAL})
    ):
        raise DomainError("require-all routing cannot publish a partial plan")


def make_result(
    problem: RoutingProblem,
    method: RoutingMethod,
    status: RoutingStatus,
    sequences: Sequences,
    *,
    started_at: float,
    solver_status: str | None = None,
    message: str | None = None,
) -> RoutingResult:
    routes = tuple(
        schedule_route(problem, i, visits) for i, visits in enumerate(sequences) if visits
    )
    result = RoutingResult(
        method=method,
        status=status,
        solver_status=solver_status,
        routes=routes,
        runtime_seconds=0,
        message=message,
        **_account(problem, routes, status),
    )
    validate_routes(problem, result)
    return result.model_copy(update={"runtime_seconds": perf_counter() - started_at})
