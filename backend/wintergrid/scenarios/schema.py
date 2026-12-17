"""Versioned schemas for synthetic inputs, timelines, and conflict fixtures."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from wintergrid.domain.common import (
    Aggregate,
    Id,
    Label,
    PositiveQuantity,
    Quantity,
    Snapshot,
    UtcTimestamp,
    Version,
)
from wintergrid.domain.delivery import Delivery, Vehicle, Volunteer, VolunteerAvailability
from wintergrid.domain.events import (
    DemandChanged,
    DisruptionEvent,
    DisruptionSource,
    VolunteerCancelled,
)
from wintergrid.domain.inventory import Inventory
from wintergrid.domain.resources import (
    Allocation,
    CollectionCenter,
    ResourceDemand,
    ResourceType,
    ResourceUnit,
    Shelter,
)

from .travel import TravelMatrix, haversine_metres

AS_OF = datetime(2026, 12, 17, 6, tzinfo=UTC)
ISOLATION_METRES = 25_000
Seed = Annotated[int, Field(strict=True, ge=0, le=2**64 - 1)]


class Preset(StrEnum):
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"
    CRITICAL_SHORTAGE = "critical-shortage"
    VOLUNTEER_CANCELLATION = "volunteer-cancellation"
    DEMAND_INCREASE = "demand-increase"
    INSUFFICIENT_TRANSPORT = "insufficient-transport"
    RESERVATION_CONFLICT = "reservation-conflict"
    SATISFIABLE = "satisfiable"
    ISOLATED_SHELTER = "isolated-shelter"

    @property
    def counts(self) -> tuple[int, int, int]:
        return {
            Preset.MEDIUM: (50, 5, 15),
            Preset.LARGE: (200, 20, 50),
            Preset.SATISFIABLE: (10, 2, 10),
        }.get(self, (10, 2, 5))


class Urgency(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class ResourceSpec(Snapshot):
    id: Id
    name: Label
    unit: ResourceUnit
    grams_per_unit: PositiveQuantity
    min_demand: PositiveQuantity
    max_demand: PositiveQuantity

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.min_demand > self.max_demand:
            raise ValueError("minimum resource demand exceeds maximum")
        return self


class UrgencyWindow(Snapshot):
    level: Urgency
    weight: PositiveQuantity = 1
    deadline_minutes: Annotated[int, Field(strict=True, ge=1, le=10_080)]


class CapacityRange(Snapshot):
    min_grams: PositiveQuantity
    max_grams: PositiveQuantity

    @model_validator(mode="after")
    def _validate_bounds(self) -> Self:
        if self.min_grams > self.max_grams:
            raise ValueError("minimum vehicle capacity exceeds maximum")
        return self


class ScenarioConfig(Snapshot):
    resources: Annotated[tuple[ResourceSpec, ...], Field(min_length=1)] = (
        ResourceSpec(
            id="blanket",
            name="Blanket",
            unit=ResourceUnit.ITEM,
            grams_per_unit=900,
            min_demand=4,
            max_demand=18,
        ),
        ResourceSpec(
            id="winter-kit",
            name="Winter kit",
            unit=ResourceUnit.KIT,
            grams_per_unit=1400,
            min_demand=2,
            max_demand=10,
        ),
    )
    urgency: Annotated[tuple[UrgencyWindow, ...], Field(min_length=1)] = (
        UrgencyWindow(level=Urgency.LOW, deadline_minutes=720),
        UrgencyWindow(level=Urgency.NORMAL, deadline_minutes=480, weight=4),
        UrgencyWindow(level=Urgency.HIGH, deadline_minutes=240, weight=3),
        UrgencyWindow(level=Urgency.CRITICAL, deadline_minutes=120),
    )
    inventory_percent: Quantity | None = None
    vehicle_capacity: CapacityRange | None = None
    estimated_speed_kph: Annotated[int, Field(strict=True, ge=1, le=130)] = 25

    @model_validator(mode="after")
    def _validate_unique_options(self) -> Self:
        if len({r.id for r in self.resources}) != len(self.resources):
            raise ValueError("duplicate configured resource ID")
        if len({window.level for window in self.urgency}) != len(self.urgency):
            raise ValueError("duplicate configured urgency level")
        return self


class DatasetMetadata(Snapshot):
    schema_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    generator_version: Literal["1.0.0"] = "1.0.0"
    classification: Literal["synthetic"]
    region: Literal["Delhi area, India"] = "Delhi area, India"
    provenance: Literal["seeded fiction; no external records"]
    preset: Preset
    seed: Seed
    as_of: UtcTimestamp


class PrioritizedDemand(Snapshot):
    request: ResourceDemand
    urgency: Urgency
    delivery_deadline: UtcTimestamp


class ReservationAttempt(Snapshot):
    reservation_id: Id
    expected_demand_version: Version
    allocation: Allocation


class ReservationConflict(Snapshot):
    inventory_id: Id
    expected_inventory_version: Version
    attempts: tuple[ReservationAttempt, ReservationAttempt]

    def validate_against(self, ledger: Inventory, demands: dict[str, ResourceDemand]) -> None:
        ledger.require_version(self.expected_inventory_version)
        first, second = self.attempts
        if (
            first.allocation.demand_id == second.allocation.demand_id
            or first.allocation.id == second.allocation.id
            or first.reservation_id == second.reservation_id
        ):
            raise ValueError("conflict requires distinct requests, allocations and reservation IDs")
        for attempt in self.attempts:
            allocation = attempt.allocation
            demand = demands.get(allocation.demand_id)
            if demand is None:
                raise ValueError("conflict references an unknown demand")
            committed = demand.allocate(
                allocation,
                expected_version=attempt.expected_demand_version,
                at=allocation.created_at,
            )
            ledger.reserve(
                attempt.reservation_id,
                committed,
                allocation.id,
                expected_version=self.expected_inventory_version,
                expected_demand_version=committed.version,
                at=allocation.created_at,
            )
        if first.allocation.quantity + second.allocation.quantity <= ledger.balance.available:
            raise ValueError("competing attempts must jointly exceed available stock")


ScenarioEvent = Annotated[
    DemandChanged | DisruptionEvent | VolunteerCancelled,
    Field(discriminator="event_type"),
]


class Scenario(Snapshot):
    metadata: DatasetMetadata
    config: ScenarioConfig
    shelters: tuple[Shelter, ...]
    centers: tuple[CollectionCenter, ...]
    resources: tuple[ResourceType, ...]
    demands: tuple[PrioritizedDemand, ...]
    inventory: tuple[Inventory, ...]
    volunteers: tuple[Volunteer, ...]
    vehicles: tuple[Vehicle, ...]
    deliveries: tuple[Delivery, ...] = ()
    events: tuple[ScenarioEvent, ...]
    travel: TravelMatrix
    reservation_conflict: ReservationConflict | None = None
    isolated_shelter_id: Id | None = None

    @model_validator(mode="after")
    def _validate_scenario(self) -> Self:
        preset = self.metadata.preset
        if (len(self.shelters), len(self.centers), len(self.volunteers)) != preset.counts:
            raise ValueError("entity counts do not match the selected preset")
        demands = {item.request.id: item.request for item in self.demands}
        entities = (
            *self.shelters,
            *self.centers,
            *self.resources,
            *self.inventory,
            *self.volunteers,
            *self.vehicles,
            *self.deliveries,
            *(item.request for item in self.demands),
        )
        if len({entity.id for entity in entities}) != len(entities):
            raise ValueError("duplicate entity ID")
        if any(entity.created_at > self.metadata.as_of for entity in entities) or any(
            entity.updated_at > self.metadata.as_of
            for entity in entities
            if isinstance(entity, Aggregate)
        ):
            raise ValueError("baseline entity timestamps must be on or before the snapshot time")
        self._validate_resources()
        self._validate_delivery_references(demands)
        self._validate_travel()
        self._validate_timeline(demands)
        self._validate_preset(demands)
        return self

    def _validate_resources(self) -> None:
        configured = {
            (spec.id, spec.name, spec.unit, spec.grams_per_unit) for spec in self.config.resources
        }
        if {(r.id, r.name, r.unit, r.grams_per_unit) for r in self.resources} != configured:
            raise ValueError("resource catalog does not match the configuration")
        stock_keys = [(row.collection_center_id, row.resource_id) for row in self.inventory]
        demand_keys = [(row.request.shelter_id, row.request.resource_id) for row in self.demands]
        resources = {r.id: r for r in self.resources}
        for keys, sites in ((stock_keys, self.centers), (demand_keys, self.shelters)):
            if len(keys) != len(set(keys)) or set(keys) != {
                (site.id, resource_id) for site in sites for resource_id in resources
            }:
                raise ValueError("duplicate, missing or unknown site/resource pair")
        windows = {window.level: window.deadline_minutes for window in self.config.urgency}
        for item in self.demands:
            minutes = windows.get(item.urgency)
            if minutes is None or item.delivery_deadline != item.request.created_at + timedelta(
                minutes=minutes
            ):
                raise ValueError("demand deadline does not match its urgency window")
        if len(self.vehicles) != len(self.volunteers):
            raise ValueError("vehicle count must match the volunteer count")
        capacity = self.config.vehicle_capacity
        if capacity and any(
            not capacity.min_grams <= v.capacity_grams <= capacity.max_grams for v in self.vehicles
        ):
            raise ValueError("vehicle capacity is outside the configured range")

    def _validate_delivery_references(self, demands: dict[str, ResourceDemand]) -> None:
        allocations = [a for demand in demands.values() for a in demand.allocations]
        allocations_by_id = {a.id: a for a in allocations}
        centers = {center.id for center in self.centers}
        if len(allocations_by_id) != len(allocations) or any(
            a.collection_center_id not in centers for a in allocations
        ):
            raise ValueError("duplicate allocation ID or unknown allocation center")
        reservations = [reservation for row in self.inventory for reservation in row.reservations]
        reservations_by_id = {reservation.id: reservation for reservation in reservations}
        reservation_allocations = {reservation.allocation.id for reservation in reservations}
        if (
            len(reservations_by_id) != len(reservations)
            or len(reservation_allocations) != len(reservations)
            or any(allocations_by_id.get(r.allocation.id) != r.allocation for r in reservations)
        ):
            raise ValueError("reservation refers to an invalid or duplicate allocation")
        resources = {resource.id: resource for resource in self.resources}
        for delivery in self.deliveries:
            reservation = reservations_by_id.get(delivery.reservation_id)
            if (
                reservation is None
                or reservation.allocation != delivery.allocation
                or resources.get(delivery.resource.id) != delivery.resource
            ):
                raise ValueError("delivery does not match its reservation or catalog resource")
        if len({delivery.reservation_id for delivery in self.deliveries}) != len(self.deliveries):
            raise ValueError("duplicate delivery reservation")
        active_deliveries = {
            volunteer.active_delivery_id
            for volunteer in self.volunteers
            if volunteer.active_delivery_id is not None
        }
        if not active_deliveries <= {delivery.id for delivery in self.deliveries}:
            raise ValueError("volunteer refers to an unknown delivery")

    def _validate_travel(self) -> None:
        sites = (*self.centers, *self.shelters)
        if self.travel.site_ids != tuple(site.id for site in sites):
            raise ValueError("travel site IDs must match centers followed by shelters")
        if self.travel.assumed_speed_kph != self.config.estimated_speed_kph:
            raise ValueError("travel speed does not match the configuration")
        for i, a in enumerate(sites):
            for j in range(i + 1, len(sites)):
                b = sites[j]
                expected = haversine_metres(
                    a.latitude_deg, a.longitude_deg, b.latitude_deg, b.longitude_deg
                )
                if self.travel.distance_metres[i][j] != expected:
                    raise ValueError("travel distance does not match site coordinates")

    def _validate_timeline(self, demands: dict[str, ResourceDemand]) -> None:
        if len({event.event_id for event in self.events}) != len(self.events):
            raise ValueError("duplicate event ID")
        timestamps = [event.timestamp for event in self.events]
        if timestamps != sorted(timestamps):
            raise ValueError("scenario events must be in timestamp order")
        if not any(isinstance(event, DisruptionEvent) for event in self.events):
            raise ValueError("a scenario requires a synthetic disruption")
        volunteers = {volunteer.id: volunteer for volunteer in self.volunteers}
        for event in self.events:
            if event.timestamp <= self.metadata.as_of:
                raise ValueError("scenario events must occur after the baseline snapshot")
            if (
                isinstance(event, DisruptionEvent)
                and event.payload.source is not DisruptionSource.SYNTHETIC
            ):
                raise ValueError("disruption events must be synthetic")
            if isinstance(event, DemandChanged):
                demand = demands.get(event.aggregate_id)
                if (
                    demand is None
                    or event.aggregate_version != demand.version + 1
                    or event.payload.shelter_id != demand.shelter_id
                    or event.payload.resource_id != demand.resource_id
                    or event.payload.requested_quantity <= demand.requested_quantity
                    or event.payload.outstanding_quantity
                    != demand.outstanding_quantity
                    + event.payload.requested_quantity
                    - demand.requested_quantity
                ):
                    raise ValueError("demand increase does not match the baseline request")
            if isinstance(event, VolunteerCancelled):
                volunteer = volunteers.get(event.aggregate_id)
                if (
                    volunteer is None
                    or volunteer.availability is not VolunteerAvailability.ASSIGNED
                    or volunteer.active_delivery_id != event.payload.delivery_id
                    or event.aggregate_version != volunteer.version + 1
                ):
                    raise ValueError("volunteer cancellation does not match a baseline assignment")

    def _validate_preset(self, demands: dict[str, ResourceDemand]) -> None:
        preset = self.metadata.preset
        if (preset is Preset.DEMAND_INCREASE) != any(
            isinstance(event, DemandChanged) for event in self.events
        ):
            raise ValueError("demand increase event does not match the selected preset")
        if (preset is Preset.VOLUNTEER_CANCELLATION) != any(
            isinstance(event, VolunteerCancelled) for event in self.events
        ):
            raise ValueError("volunteer cancellation event does not match the selected preset")
        if (preset is Preset.RESERVATION_CONFLICT) != (self.reservation_conflict is not None):
            raise ValueError("reservation conflict fixture does not match the selected preset")
        if self.reservation_conflict is not None:
            ledgers = {row.id: row for row in self.inventory}
            contested = ledgers.get(self.reservation_conflict.inventory_id)
            if contested is None:
                raise ValueError("conflict inventory ID is unknown")
            self.reservation_conflict.validate_against(contested, demands)
        if (preset is Preset.ISOLATED_SHELTER) != (self.isolated_shelter_id is not None):
            raise ValueError("isolated site does not match the selected preset")
        if self.isolated_shelter_id is not None:
            if self.isolated_shelter_id not in {shelter.id for shelter in self.shelters}:
                raise ValueError("isolated site must refer to a shelter")
            i = self.travel.site_ids.index(self.isolated_shelter_id)
            if min(self.travel.distance_metres[i][: len(self.centers)]) < ISOLATION_METRES:
                raise ValueError("isolated shelter is too close to a collection center")
        if preset is Preset.CRITICAL_SHORTAGE:
            self._validate_shortage()
        if preset is Preset.INSUFFICIENT_TRANSPORT:
            max_capacity = max(vehicle.capacity_grams for vehicle in self.vehicles)
            if not any(resource.grams_per_unit > max_capacity for resource in self.resources):
                raise ValueError("insufficient transport requires a unit too heavy for any vehicle")
        if preset is Preset.SATISFIABLE:
            self._validate_direct_trips()

    def _validate_shortage(self) -> None:
        stock = dict.fromkeys((resource.id for resource in self.resources), 0)
        for ledger in self.inventory:
            stock[ledger.resource_id] += ledger.balance.available
        for demand in self.demands:
            stock[demand.request.resource_id] -= demand.request.outstanding_quantity
        if min(stock.values()) >= 0:
            raise ValueError("critical shortage requires unmet stock demand")

    def _validate_direct_trips(self) -> None:
        origin = self.centers[0].id
        available = {
            ledger.resource_id: ledger.balance.available
            for ledger in self.inventory
            if ledger.collection_center_id == origin
        }
        unit_grams = {resource.id: resource.grams_per_unit for resource in self.resources}
        loads = dict.fromkeys((shelter.id for shelter in self.shelters), 0)
        for item in self.demands:
            demand = item.request
            available[demand.resource_id] -= demand.outstanding_quantity
            loads[demand.shelter_id] += demand.outstanding_quantity * unit_grams[demand.resource_id]
            duration = self.travel.duration_seconds[0][
                self.travel.site_ids.index(demand.shelter_id)
            ]
            if (item.delivery_deadline - self.metadata.as_of).total_seconds() < duration:
                raise ValueError(
                    "satisfiable preset requires every deadline to allow a direct trip"
                )
        capacities = sorted(vehicle.capacity_grams for vehicle in self.vehicles)
        if (
            min(available.values()) < 0
            or sum(v.availability is VolunteerAvailability.AVAILABLE for v in self.volunteers)
            < len(loads)
            or len(capacities) < len(loads)
            or any(
                load > capacity
                for load, capacity in zip(
                    sorted(loads.values()), capacities[-len(loads) :], strict=True
                )
            )
        ):
            raise ValueError("satisfiable preset requires stock and one feasible trip per shelter")
