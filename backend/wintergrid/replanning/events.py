"""Apply disruption facts without modifying published route assignments."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

from wintergrid.domain.common import DomainError
from wintergrid.domain.events import (
    DemandChanged,
    InventoryChange,
    InventoryChanged,
    VolunteerCancelled,
)
from wintergrid.domain.resources import Allocation
from wintergrid.inventory import InventoryService, Receive, Transition

from .models import (
    DonationReceived,
    Head,
    PlanningEvent,
    PlanningRequested,
    RequestOpened,
    ReservationReleased,
    TravelChanged,
    UrgencyChanged,
    VolunteerUnavailable,
)
from .store import StagedRepository, record


def stock_key(center: str, resource: str) -> str:
    return f"stock#{center}#{resource}"


@dataclass(frozen=True)
class Impact:
    demands: frozenset[str] = frozenset()
    volunteers: frozenset[str] = frozenset()
    leg: tuple[str, str] | None = None
    resource: str | None = None
    batch: str | None = None
    released: tuple[Allocation, ...] = ()


def stream(event: PlanningEvent) -> str:
    if isinstance(event, TravelChanged):
        return f"travel/{event.payload.origin}/{event.payload.destination}"
    family = {
        "demand.opened": "demand",
        "demand.changed": "demand",
        "volunteer.unavailable": "volunteer",
        "volunteer.cancelled": "volunteer",
    }.get(event.event_type, event.event_type)
    return f"{family}/{event.aggregate_id}"


def apply_event(
    event: PlanningEvent, head: Head, staged: StagedRepository, scenario
) -> tuple[Head, Impact]:
    inventory = InventoryService(staged)
    event_op = "event-" + sha256(event.event_id.encode()).hexdigest()[:40]
    now = max(head.as_of, event.timestamp)
    known = {row.request.id: row.delivery_deadline for row in scenario.demands} | head.requests
    impact = Impact()
    updates: dict = {
        "as_of": now,
        "cursors": {**head.cursors, stream(event): event.aggregate_version},
    }
    if isinstance(event, PlanningRequested):
        if set(event.payload) - known.keys():
            raise DomainError("unknown planning demand")
        impact = Impact(demands=frozenset(event.payload))
    elif isinstance(event, VolunteerUnavailable | VolunteerCancelled):
        if event.aggregate_id not in {volunteer.id for volunteer in scenario.volunteers}:
            raise DomainError("unknown volunteer")
        updates["unavailable"] = tuple(sorted({*head.unavailable, event.aggregate_id}))
        impact = Impact(volunteers=frozenset({event.aggregate_id}))
    elif isinstance(event, DonationReceived):
        payload = event.payload
        inventory.execute(
            Receive(
                operation_id=event_op,
                at=event.timestamp,
                collection_center_id=payload.collection_center_id,
                resource_id=payload.resource_id,
                quantity=payload.quantity,
            )
        )
        impact = Impact(resource=payload.resource_id)
    elif isinstance(event, InventoryChanged):
        payload = event.payload
        stock = inventory.stock(payload.collection_center_id, payload.resource_id)
        if stock.id != event.aggregate_id or stock.version < event.aggregate_version:
            raise DomainError("inventory notification precedes its durable ledger update")
        if stock.version == event.aggregate_version and stock.balance != payload.balance:
            raise DomainError("inventory notification conflicts with durable ledger balance")
        if payload.change is InventoryChange.RECEIVED:
            impact = Impact(resource=payload.resource_id)
        elif payload.change is InventoryChange.RELEASED:
            reservation = stock.reservation(payload.reservation_id)
            impact = Impact(demands=frozenset({reservation.allocation.demand_id}))
        else:
            raise DomainError("unsupported inventory notification")
    elif isinstance(event, RequestOpened):
        row = event.payload
        demand = row.request
        key = f"demand#{demand.id}"
        if demand.id != event.aggregate_id or demand.id in known or staged.get(key) is not None:
            raise DomainError("new shelter request must have a fresh matching demand ID")
        if (
            demand.shelter_id not in {shelter.id for shelter in scenario.shelters}
            or demand.resource_id not in {resource.id for resource in scenario.resources}
            or demand.allocations
            or demand.released_allocation_ids
            or demand.version != 1
            or demand.created_at > event.timestamp
            or demand.updated_at > event.timestamp
        ):
            raise DomainError("invalid new request in this operational layout")
        staged.dirty[key] = record(key, demand, demand.version)
        updates["requests"] = {**head.requests, demand.id: row.delivery_deadline}
        updates["urgency"] = {**head.urgency, demand.id: row.urgency}
        impact = Impact(demands=frozenset({demand.id}))
    elif isinstance(event, DemandChanged | UrgencyChanged):
        if event.aggregate_id not in known:
            raise DomainError("unknown shelter request")
        demand = inventory.demand(event.aggregate_id)
        if isinstance(event, DemandChanged):
            payload = event.payload
            if (payload.shelter_id, payload.resource_id) != (demand.shelter_id, demand.resource_id):
                raise DomainError("demand event mismatches durable shelter or resource")
            # Outstanding in the event is a producer observation. Durable
            # commitments determine current outstanding after the absolute revision.
            pending = head.pending_quantity.copy()
            committed = demand.requested_quantity - demand.outstanding_quantity
            if payload.requested_quantity < committed:
                pending[demand.id] = payload.requested_quantity
            else:
                revised = demand.revise_quantity(
                    payload.requested_quantity,
                    expected_version=demand.version,
                    at=max(event.timestamp, demand.updated_at),
                )
                key = f"demand#{demand.id}"
                staged.dirty[key] = record(key, revised, revised.version)
                pending.pop(demand.id, None)
            updates["pending_quantity"] = pending
        else:
            updates["urgency"] = {**head.urgency, demand.id: event.payload}
        impact = Impact(demands=frozenset({demand.id}))
    elif isinstance(event, TravelChanged):
        leg = event.payload
        if {leg.origin, leg.destination} - set(scenario.travel.site_ids):
            raise DomainError("travel event references an unknown site")
        updates["legs"] = {**head.legs, f"{leg.origin}/{leg.destination}": leg}
        impact = Impact(leg=(leg.origin, leg.destination))
    elif isinstance(event, ReservationReleased):
        batch = inventory.batch(event.aggregate_id)
        terminal = "cancelled" if event.payload == "cancel" else "expired"
        if batch.status.value != terminal:
            inventory.execute(
                Transition(
                    operation_id=event_op,
                    at=event.timestamp,
                    kind=event.payload,
                    batch_id=batch.id,
                    expected_batch_version=batch.version,
                )
            )
        impact = Impact(
            demands=frozenset(allocation.demand_id for allocation in batch.allocations),
            batch=batch.id,
            released=batch.allocations if batch.status.value != terminal else (),
        )
    return head.model_copy(update=updates), impact


def assignment_counts(routes) -> Counter[tuple[str, str, str]]:
    totals: Counter = Counter()
    for routed in routes:
        for booking in routed.bookings:
            a = booking.allocation
            totals[a.demand_id, a.collection_center_id, routed.route.volunteer_id] += a.quantity
    return totals
