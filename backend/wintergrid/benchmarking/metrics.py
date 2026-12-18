"""Score planned coverage and independently verify persisted routes."""

from collections import Counter, defaultdict
from itertools import pairwise

from wintergrid.allocation.problem import URGENCY_WEIGHT
from wintergrid.inventory import InventoryService
from wintergrid.inventory.models import BatchStatus
from wintergrid.replanning.planning import validate_replacement
from wintergrid.replanning.store import StagedRepository
from wintergrid.routing.results import StopKind
from wintergrid.scenarios.schema import Urgency


def coverage(demands, quantities, *, requested=False):
    weighted = total = served = 0
    minima = defaultdict(list)
    critical_missing = defaultdict(int)
    for row in demands:
        demand = row.request
        quantity = demand.requested_quantity if requested else demand.outstanding_quantity
        if not quantity:
            continue
        covered = min(quantity, quantities[demand.id])
        difference = quantity - covered
        total += quantity
        served += covered
        weighted += URGENCY_WEIGHT[row.urgency] * difference
        minima[row.urgency].append(10_000 * covered // quantity)
        if row.urgency is Urgency.CRITICAL:
            critical_missing[demand.shelter_id] += difference
    return {
        "urgency_weighted_unmet": weighted,
        "requested": total,
        "covered": served,
        "critical_shelters_full": sum(value == 0 for value in critical_missing.values()),
        "critical_shelters_total": len(critical_missing),
        "fairness_bps": sum(min(group) for group in minima.values()) // len(minima)
        if minima
        else None,
    }


def audit_publication(repo, scenario, head, plan, protected, original_plan, config):
    """Replay the published plan without using a solver or replanning output counters."""
    saved = {entry.batch_id: entry for route in plan.routes for entry in route.bookings}
    service = InventoryService(repo)
    for batch, (booking, status, route) in protected.items():
        if (
            saved.get(batch) != booking
            or service.batch(batch).status != status
            or route not in plan.routes
        ):
            raise ValueError("protected custody or its frozen route changed")
    validate_replacement(plan, (), StagedRepository(repo), set(head.disabled_vehicles))
    resources = {resource.id: resource.grams_per_unit for resource in scenario.resources}
    deadlines = {row.request.id: row.delivery_deadline for row in scenario.demands}
    ids = {site: index for index, site in enumerate(scenario.travel.site_ids)}
    vehicles = {vehicle.id: vehicle for vehicle in scenario.vehicles}
    original_routes = {entry.route.vehicle_id: entry for entry in original_plan.routes}
    closures = {(leg.origin, leg.destination) for leg in head.legs.values() if leg.closed}
    quantities = Counter()
    metres = capacity_errors = deadline_errors = 0
    for entry in plan.routes:
        route = entry.route
        active = route.vehicle_id not in head.disabled_vehicles
        reference = original_routes.get(route.vehicle_id)
        if not active and entry != reference:
            raise ValueError("disabled route diverged from its prior route")
        if active and route.volunteer_id in head.unavailable:
            raise ValueError("active route kept a withdrawn volunteer")
        if vehicles[route.vehicle_id].capacity_grams != route.capacity_grams:
            raise ValueError("route capacity differs from the vehicle")
        booked = {item.allocation.id: item for item in entry.bookings}
        load = route_distance = 0
        if (route.stops[0].kind, route.stops[-1].kind) != (StopKind.START, StopKind.END):
            raise ValueError("route missing depot boundaries")
        duration = (route.stops[-1].departure_at - route.stops[0].departure_at).total_seconds()
        if duration != route.duration_seconds or duration > config.shift_seconds:
            raise ValueError("route failed shift-time reconciliation")
        for previous, stop in pairwise(route.stops):
            a, b = ids[previous.site_id], ids[stop.site_id]
            route_distance += scenario.travel.distance_metres[a][b]
            elapsed = (stop.arrival_at - previous.departure_at).total_seconds()
            if elapsed < scenario.travel.duration_seconds[a][b]:
                raise ValueError("route schedules less than the estimated travel time")
            if active and (previous.site_id, stop.site_id) in closures:
                raise ValueError("active route uses a closed road leg")
            if stop.allocation_id:
                item = booked[stop.allocation_id].allocation
                service_time = (stop.departure_at - stop.service_start_at).total_seconds()
                if service_time != config.service_seconds:
                    raise ValueError("route scheduled incorrect service time")
                grams = resources[item.resource_id] * stop.quantity
                load += grams if stop.kind is StopKind.PICKUP else -grams
                if stop.kind is StopKind.DELIVERY and stop.departure_at > deadlines[item.demand_id]:
                    deadline_errors += 1
            if load != stop.load_after_grams or not 0 <= load <= route.capacity_grams:
                capacity_errors += 1
        if load or route_distance != route.distance_metres:
            raise ValueError("route distance or final vehicle load failed independent replay")
        if active:
            metres += route_distance
        for item in entry.bookings:
            batch = service.batch(item.batch_id)
            if batch.status is BatchStatus.DELIVERED or (
                active
                and (
                    batch.status is BatchStatus.IN_TRANSIT
                    or batch.status is BatchStatus.RESERVED
                    and batch.expires_at > head.as_of
                )
            ):
                quantities[item.allocation.demand_id] += item.allocation.quantity
    rows = tuple(
        row.model_copy(
            update={
                "request": service.demand(row.request.id),
                "urgency": head.urgency.get(row.request.id, row.urgency),
            }
        )
        for row in scenario.demands
    )
    return {
        **coverage(rows, quantities, requested=True),
        "travel_metres": metres,
        "capacity_violations": capacity_errors,
        "deadline_violations": deadline_errors,
        "protected_commitments": len(protected),
    }
