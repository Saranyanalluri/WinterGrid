"""Disruption inputs and durable replanning snapshots."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from wintergrid.domain.common import Id, PositiveQuantity, Quantity, Snapshot, UtcTimestamp, Version
from wintergrid.domain.events import (
    DemandChanged,
    EventEnvelope,
    InventoryChanged,
    VolunteerCancelled,
)
from wintergrid.domain.resources import Allocation
from wintergrid.inventory.models import TransitionKind
from wintergrid.providers.models import RouteBasis, Weather, WeatherRule
from wintergrid.routing.results import PlannedRoute
from wintergrid.scenarios.schema import PrioritizedDemand, Urgency


class VolunteerUnavailable(EventEnvelope):
    event_type: Literal["volunteer.unavailable"] = "volunteer.unavailable"
    payload: Literal["unavailable"] = "unavailable"


class Donation(Snapshot):
    collection_center_id: Id
    resource_id: Id
    quantity: PositiveQuantity


class DonationReceived(EventEnvelope):
    event_type: Literal["donation.received"] = "donation.received"
    payload: Donation


class UrgencyChanged(EventEnvelope):
    event_type: Literal["demand.urgency.changed"] = "demand.urgency.changed"
    payload: Urgency


class RequestOpened(EventEnvelope):
    event_type: Literal["demand.opened"] = "demand.opened"
    payload: PrioritizedDemand


class TravelLeg(Snapshot):
    origin: Id
    destination: Id
    distance_metres: Quantity | None = None
    duration_seconds: Quantity | None = None
    closed: bool = False

    @model_validator(mode="after")
    def _different_sites(self) -> Self:
        if self.origin == self.destination:
            raise ValueError("travel events require different sites")
        return self


class TravelChanged(EventEnvelope):
    event_type: Literal["travel.changed"] = "travel.changed"
    payload: TravelLeg


class ReservationReleased(EventEnvelope):
    event_type: Literal["reservation.released"] = "reservation.released"
    payload: Literal[TransitionKind.CANCEL, TransitionKind.EXPIRE]


class PlanningRequested(EventEnvelope):
    event_type: Literal["planning.requested"] = "planning.requested"
    payload: Annotated[tuple[Id, ...], Field(min_length=1, max_length=50)]


PlanningEvent = Annotated[
    VolunteerUnavailable
    | VolunteerCancelled
    | DonationReceived
    | InventoryChanged
    | DemandChanged
    | UrgencyChanged
    | RequestOpened
    | TravelChanged
    | ReservationReleased
    | PlanningRequested,
    Field(discriminator="event_type"),
]
EVENT_ADAPTER = TypeAdapter(PlanningEvent)


class PlanningStatus(StrEnum):
    ACTIVE = "active"
    DEGRADED = "degraded"
    RECOVERY_REQUIRED = "recovery_required"
    IGNORED = "ignored_stale_event"
    DEFERRED = "deferred_sequence_gap"


class Mode(StrEnum):
    INCREMENTAL = "incremental"
    FULL = "full"
    STATIC = "static"


class Recovery(Snapshot):
    vehicle_id: Id
    volunteer_id: Id
    allocation_ids: tuple[Id, ...]
    reason: str


class Head(Snapshot):
    revision: Version = 1
    plan_version: Version = 1
    layout_hash: str
    as_of: UtcTimestamp
    unavailable: tuple[Id, ...] = ()
    available: tuple[Id, ...] = ()
    requests: dict[Id, UtcTimestamp] = Field(default_factory=dict)
    urgency: dict[Id, Urgency] = Field(default_factory=dict)
    pending_quantity: dict[Id, Quantity] = Field(default_factory=dict)
    legs: dict[str, TravelLeg] = Field(default_factory=dict)
    cursors: dict[str, Version] = Field(default_factory=dict)
    disabled_vehicles: tuple[Id, ...] = ()
    recovery: tuple[Recovery, ...] = ()
    status: PlanningStatus = PlanningStatus.ACTIVE


class Booking(Snapshot):
    allocation: Allocation
    batch_id: Id


class BookedRoute(Snapshot):
    route: PlannedRoute
    bookings: tuple[Booking, ...]
    basis: RouteBasis = RouteBasis(method="mixed_matrix")


class PublishedPlan(Snapshot):
    version: Version
    routes: tuple[BookedRoute, ...] = ()
    weather: Weather | None = None
    weather_rule: WeatherRule | None = None


class Measures(Snapshot):
    weighted_unmet: Quantity
    requested: Quantity
    covered: Quantity
    travel_metres: Quantity


class ReplanResult(Snapshot):
    event_id: Id
    event_type: str
    aggregate_id: Id
    mode: Mode
    status: PlanningStatus
    previous_version: Version
    new_version: Version
    affected_vehicles: tuple[Id, ...] = ()
    affected_demands: tuple[Id, ...] = ()
    preserved_commitments: tuple[Id, ...] = ()
    changed_vehicles: tuple[Id, ...] = ()
    assignment_changes: Quantity = 0
    released: tuple[Allocation, ...] = ()
    reserved: tuple[Allocation, ...] = ()
    recovery: tuple[Recovery, ...] = ()
    before: Measures
    after: Measures
    candidate: Measures | None = None
    atomic_actions: Quantity | None = None
    allocation_status: str | None = None
    routing_status: str | None = None
    runtime_seconds: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    explanation: str


class ProcessedEvent(Snapshot):
    event: PlanningEvent
    result: ReplanResult


class PlanOwner(Snapshot):
    plan_id: Id
