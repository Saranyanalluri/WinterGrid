"""Assemble routing inputs and reconcile planned quantities with persisted commitments."""

from collections import Counter
from dataclasses import dataclass

from wintergrid.allocation import AllocationProblem
from wintergrid.allocation.problem import URGENCY_WEIGHT, Distance
from wintergrid.domain.common import DomainError
from wintergrid.domain.delivery import Volunteer, VolunteerAvailability
from wintergrid.domain.resources import ResourceDemand
from wintergrid.inventory import InventoryService
from wintergrid.inventory.models import BatchStatus
from wintergrid.providers.models import ProviderInputs
from wintergrid.routing.model import OperationalRouting, TravelCosts
from wintergrid.routing.results import StopKind
from wintergrid.scenarios.schema import PrioritizedDemand

from .events import Impact
from .models import BookedRoute, Head, Measures, PublishedPlan, Recovery
from .store import StagedRepository


@dataclass(frozen=True)
class Selection:
    mutable: tuple[BookedRoute, ...]
    frozen: tuple[BookedRoute, ...]
    unsafe: frozenset[str]
    recovery: tuple[Recovery, ...]
    demands: frozenset[str]
    guards: set[str]


def effective_volunteer(volunteer: Volunteer, head: Head) -> Volunteer:
    if volunteer.id in head.unavailable:
        availability = VolunteerAvailability.UNAVAILABLE
    elif volunteer.id in head.available:
        availability = VolunteerAvailability.AVAILABLE
    else:
        return volunteer
    return volunteer.model_copy(update={"availability": availability, "active_delivery_id": None})


def snapshot_inputs(
    stage: StagedRepository,
    scenario,
    head: Head,
    shift_seconds: int,
    external: ProviderInputs | None = None,
):
    external = external or ProviderInputs()
    deadlines = {row.request.id: row.delivery_deadline for row in scenario.demands} | head.requests
    urgency = {row.request.id: row.urgency for row in scenario.demands} | head.urgency
    stage.read(
        tuple(
            [f"demand#{key}" for key in deadlines]
            + [f"stock#{row.collection_center_id}#{row.resource_id}" for row in scenario.inventory]
        )
    )
    service = InventoryService(stage)
    demands = tuple(
        PrioritizedDemand(
            request=service.demand(key),
            urgency=external.rule.priority(urgency[key], external.weather),
            delivery_deadline=deadline,
        )
        for key, deadline in sorted(deadlines.items())
    )
    stock = tuple(
        service.stock(row.collection_center_id, row.resource_id) for row in scenario.inventory
    )
    volunteers = tuple(effective_volunteer(volunteer, head) for volunteer in scenario.volunteers)
    travel = scenario.travel
    sites = {site: index for index, site in enumerate(travel.site_ids)}
    distances = [list(row) for row in travel.distance_metres]
    durations = [list(row) for row in travel.duration_seconds]
    roads = external.roads
    if roads is not None:
        if roads.site_ids != travel.site_ids:
            raise DomainError("road matrix does not match scenario")
        for i, row in enumerate(roads.seconds):
            for j, seconds in enumerate(row):
                if seconds is None:
                    durations[i][j] = shift_seconds + 1
                else:
                    durations[i][j] = seconds
                    distances[i][j] = roads.metres[i][j]
    for leg in head.legs.values():
        a, b = sites[leg.origin], sites[leg.destination]
        if roads is not None and roads.seconds[a][b] is None:
            continue
        if leg.distance_metres is not None:
            distances[a][b] = leg.distance_metres
        if leg.closed:
            durations[a][b] = shift_seconds + 1
        elif leg.duration_seconds is not None:
            durations[a][b] = leg.duration_seconds
    costs = TravelCosts(travel.site_ids, tuple(map(tuple, distances)), tuple(map(tuple, durations)))
    return OperationalRouting(
        head.as_of,
        scenario.centers,
        scenario.vehicles,
        volunteers,
        demands,
        scenario.resources,
        costs,
    ), stock


def select_routes(
    stage: StagedRepository,
    head: Head,
    plan: PublishedPlan,
    impact: Impact,
    *,
    full: bool,
    unreachable: frozenset[tuple[str, str]] = frozenset(),
) -> Selection:
    guards = {f"batch#{booking.batch_id}" for route in plan.routes for booking in route.bookings}
    stage.read(tuple(sorted(guards)))
    inventory = InventoryService(stage)
    mutable, frozen, recovery = [], [], []
    unsafe = set()
    targeted = set(impact.demands)
    for booked in plan.routes:
        route = booked.route
        states = {entry.batch_id: inventory.batch(entry.batch_id) for entry in booked.bookings}
        eligible = [
            item for item in booked.bookings if states[item.batch_id].status is BatchStatus.RESERVED
        ]
        carrying = [
            item
            for item in booked.bookings
            if states[item.batch_id].status is BatchStatus.IN_TRANSIT
        ]
        delivered = [
            item
            for item in booked.bookings
            if states[item.batch_id].status is BatchStatus.DELIVERED
        ]
        prior = {item.allocation.id for item in eligible}
        active = eligible or carrying
        legs = {(a.site_id, b.site_id) for a, b in zip(route.stops, route.stops[1:], strict=False)}
        blocked_leg = bool(legs & unreachable) or any(
            leg.closed and (leg.origin, leg.destination) in legs for leg in head.legs.values()
        )
        changed_leg = impact.leg in legs
        unavailable = route.volunteer_id in head.unavailable
        missed_pickup = any(
            stop.kind is StopKind.PICKUP
            and stop.allocation_id in prior
            and stop.service_start_at < head.as_of
            for stop in route.stops
        )
        revoked = any(
            state.status in {BatchStatus.CANCELLED, BatchStatus.EXPIRED}
            for state in states.values()
        )
        expired = any(states[item.batch_id].expires_at <= head.as_of for item in eligible)
        reduced = any(item.allocation.demand_id in head.pending_quantity for item in eligible)
        unsafe_route = bool(
            active
            and (unavailable or blocked_leg or changed_leg or missed_pickup or expired or reduced)
        )
        unsafe_route |= revoked
        if unsafe_route:
            unsafe.add(route.vehicle_id)
        affected = (
            full
            or unsafe_route
            or route.vehicle_id in head.disabled_vehicles
            or route.volunteer_id in impact.volunteers
            or any(
                entry.allocation.demand_id in impact.demands or entry.batch_id == impact.batch
                for entry in booked.bookings
            )
        )
        if carrying and (unavailable or blocked_leg or changed_leg or revoked):
            recovery.append(
                Recovery(
                    vehicle_id=route.vehicle_id,
                    volunteer_id=route.volunteer_id,
                    allocation_ids=tuple(sorted(item.allocation.id for item in carrying)),
                    reason="verify_cargo_custody_and_safe_handoff",
                )
            )
        if affected and not (carrying or delivered):
            mutable.append(booked)
            targeted.update(item.allocation.demand_id for item in booked.bookings)
        else:
            frozen.append(booked)
    return Selection(
        tuple(mutable),
        tuple(frozen),
        frozenset(unsafe),
        tuple(recovery),
        frozenset(targeted),
        guards,
    )


def allocation_problem(
    inputs: OperationalRouting, stock, selected: set[str], closed: set[tuple[str, str]]
) -> AllocationProblem:
    indices = {site: i for i, site in enumerate(inputs.travel.site_ids)}
    scoped = {item.request.shelter_id for item in inputs.demands if item.request.id in selected}
    # Other demand commitments against these stock ledgers still count. Their
    # outstanding quantity is set to zero in the solver-only request snapshots.
    demands = tuple(
        item
        if item.request.id in selected
        else item.model_copy(
            update={
                "request": ResourceDemand.model_validate(
                    {
                        **item.request.model_dump(),
                        "requested_quantity": item.request.requested_quantity
                        - item.request.outstanding_quantity,
                    }
                )
            }
        )
        for item in inputs.demands
    )
    return AllocationProblem(
        as_of=max(
            inputs.as_of,
            *(row.updated_at for row in stock),
            *(row.request.updated_at for row in demands),
        ),
        demands=demands,
        inventory=stock,
        distances=tuple(
            Distance(
                collection_center_id=center.id,
                shelter_id=shelter,
                metres=inputs.travel.distance_metres[indices[center.id]][indices[shelter]],
            )
            for center in inputs.centers
            for shelter in sorted(scoped)
            if (center.id, shelter) not in closed
        ),
    )


def measure(
    stage: StagedRepository, inputs: OperationalRouting, plan: PublishedPlan, disabled: set[str]
) -> Measures:
    inventory = InventoryService(stage)
    booked = Counter()
    travel = 0
    for route in plan.routes:
        active = route.route.vehicle_id not in disabled
        travel += route.route.distance_metres if active else 0
        for entry in route.bookings:
            batch = inventory.batch(entry.batch_id)
            if batch.status is BatchStatus.DELIVERED or (
                active
                and batch.status in {BatchStatus.RESERVED, BatchStatus.IN_TRANSIT}
                and (batch.status is BatchStatus.IN_TRANSIT or batch.expires_at > inputs.as_of)
            ):
                booked[entry.allocation.demand_id] += entry.allocation.quantity
    covered = {
        row.request.id: min(booked[row.request.id], row.request.requested_quantity)
        for row in inputs.demands
    }
    return Measures(
        weighted_unmet=sum(
            URGENCY_WEIGHT[row.urgency] * (row.request.requested_quantity - covered[row.request.id])
            for row in inputs.demands
        ),
        requested=sum(row.request.requested_quantity for row in inputs.demands),
        covered=sum(covered.values()),
        travel_metres=travel,
    )


def validate_replacement(
    plan: PublishedPlan,
    frozen: tuple[BookedRoute, ...],
    staged: StagedRepository,
    disabled: set[str],
) -> None:
    if len({route.route.vehicle_id for route in plan.routes}) != len(plan.routes) or len(
        {route.route.volunteer_id for route in plan.routes}
    ) != len(plan.routes):
        raise DomainError("published plan duplicates a vehicle or volunteer")
    if any(route not in plan.routes for route in frozen):
        raise DomainError("a frozen route was modified")
    inventory = InventoryService(staged)
    allocations = set()
    batches = set()
    for booked in plan.routes:
        route = booked.route
        active = route.vehicle_id not in disabled
        by_id = {entry.allocation.id: entry for entry in booked.bookings}
        if len(by_id) != len(booked.bookings):
            raise DomainError("route has repeated bookings")
        pending = set()
        completed = set()
        for stop in route.stops[1:-1]:
            if stop.allocation_id not in by_id:
                raise DomainError("route stop has no matching booked allocation")
            entry = by_id[stop.allocation_id]
            item = entry.allocation
            expected_site = (
                item.collection_center_id if stop.kind is StopKind.PICKUP else item.shelter_id
            )
            if (stop.site_id, stop.resource_id, stop.quantity) != (
                expected_site,
                item.resource_id,
                item.quantity,
            ):
                raise DomainError("route stop loses or changes booked stock")
            if stop.kind is StopKind.PICKUP and item.id not in pending | completed:
                pending.add(item.id)
            elif stop.kind is StopKind.DELIVERY and item.id in pending:
                pending.remove(item.id)
                completed.add(item.id)
            else:
                raise DomainError("route duplicates a stop or violates pickup precedence")
        if pending or completed != by_id.keys():
            raise DomainError("route fails to deliver every booked quantity")
        for entry in booked.bookings:
            item = entry.allocation
            if item.id in allocations or entry.batch_id in batches:
                raise DomainError("allocation or reservation appears on multiple routes")
            allocations.add(item.id)
            batches.add(entry.batch_id)
            batch = inventory.batch(entry.batch_id)
            delivery = inventory.delivery(item.id)
            if batch.allocations != (item,) or delivery.allocation != item:
                raise DomainError("published booking does not match durable stock and delivery")
            if active and batch.status in {BatchStatus.CANCELLED, BatchStatus.EXPIRED}:
                raise DomainError("executable route refers to released stock")
            if booked in frozen and (
                f"batch#{entry.batch_id}" in staged.dirty or f"delivery#{item.id}" in staged.dirty
            ):
                raise DomainError("publication changes a protected commitment")
