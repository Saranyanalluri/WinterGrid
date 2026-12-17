"""Volunteer, delivery, route, and optimization plan invariants."""

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from .common import Aggregate, DomainError, Entity, Id, Label, PositiveQuantity, UtcTimestamp
from .inventory import Inventory, ReservationStatus
from .resources import Allocation, ResourceType


class VolunteerAvailability(StrEnum):
    AVAILABLE = "available"
    ASSIGNED = "assigned"
    UNAVAILABLE = "unavailable"


_VOLUNTEER_TRANSITIONS = {
    VolunteerAvailability.AVAILABLE: {
        VolunteerAvailability.ASSIGNED,
        VolunteerAvailability.UNAVAILABLE,
    },
    VolunteerAvailability.ASSIGNED: {
        VolunteerAvailability.AVAILABLE,
        VolunteerAvailability.UNAVAILABLE,
    },
    VolunteerAvailability.UNAVAILABLE: {VolunteerAvailability.AVAILABLE},
}


class Volunteer(Aggregate):
    name: Label
    availability: VolunteerAvailability = VolunteerAvailability.AVAILABLE
    active_delivery_id: Id | None = None

    @model_validator(mode="after")
    def _validate_assignment(self) -> Self:
        if (self.availability == VolunteerAvailability.ASSIGNED) != bool(self.active_delivery_id):
            raise ValueError("only assigned volunteers have an active delivery")
        return self

    def transition(
        self,
        availability: VolunteerAvailability,
        *,
        expected_version: int,
        at: UtcTimestamp,
        delivery_id: Id | None = None,
    ) -> Self:
        self.require_version(expected_version)
        if availability not in _VOLUNTEER_TRANSITIONS[self.availability]:
            raise DomainError(
                f"invalid volunteer transition: {self.availability} -> {availability}"
            )
        if self.availability == VolunteerAvailability.ASSIGNED:
            if delivery_id != self.active_delivery_id:
                raise DomainError("assignment release must identify the active delivery")
        elif availability != VolunteerAvailability.ASSIGNED and delivery_id is not None:
            raise DomainError("delivery ID is only used when assigning or releasing a volunteer")
        return self._evolve(
            availability=availability,
            active_delivery_id=delivery_id
            if availability == VolunteerAvailability.ASSIGNED
            else None,
            expected_version=expected_version,
            at=at,
        )


class Vehicle(Aggregate):
    name: Label
    capacity_grams: PositiveQuantity


class DeliveryStatus(StrEnum):
    PLANNED = "planned"
    IN_TRANSIT = "in_transit"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


_DELIVERY_TRANSITIONS = {
    DeliveryStatus.PLANNED: {DeliveryStatus.IN_TRANSIT, DeliveryStatus.CANCELLED},
    DeliveryStatus.IN_TRANSIT: {DeliveryStatus.COMPLETED},
}
_RESERVATION_BY_DELIVERY_STATUS = {
    DeliveryStatus.PLANNED: ReservationStatus.RESERVED,
    DeliveryStatus.IN_TRANSIT: ReservationStatus.IN_TRANSIT,
    DeliveryStatus.COMPLETED: ReservationStatus.DELIVERED,
    DeliveryStatus.CANCELLED: ReservationStatus.CANCELLED,
}


class Delivery(Aggregate):
    reservation_id: Id
    allocation: Allocation
    resource: ResourceType
    status: DeliveryStatus = DeliveryStatus.PLANNED
    completed_at: UtcTimestamp | None = None

    @property
    def load_grams(self) -> int:
        return self.allocation.quantity * self.resource.grams_per_unit

    @model_validator(mode="after")
    def _validate_delivery(self) -> Self:
        if self.resource.id != self.allocation.resource_id:
            raise ValueError("delivery resource does not match the allocation")
        if self.status == DeliveryStatus.COMPLETED:
            if self.completed_at != self.updated_at:
                raise ValueError("completed delivery must have a completion timestamp")
        elif self.completed_at is not None:
            raise ValueError("completion timestamp is only valid for a completed delivery")
        return self

    def _transition(
        self, status: DeliveryStatus, *, expected_version: int, at: UtcTimestamp
    ) -> Self:
        self.require_version(expected_version)
        if status not in _DELIVERY_TRANSITIONS.get(self.status, set()):
            raise DomainError(f"invalid delivery transition: {self.status} -> {status}")
        return self._evolve(
            status=status,
            completed_at=at if status == DeliveryStatus.COMPLETED else None,
            expected_version=expected_version,
            at=at,
        )


def transition_delivery(
    delivery: Delivery,
    inventory: Inventory,
    status: DeliveryStatus,
    *,
    expected_delivery_version: int,
    expected_inventory_version: int,
    expected_reservation_version: int,
    at: UtcTimestamp,
) -> tuple[Delivery, Inventory]:
    """Advance matching delivery and reservation snapshots with the same stock movement."""
    updated_delivery = delivery._transition(
        status, expected_version=expected_delivery_version, at=at
    )
    inventory.require_version(expected_inventory_version)
    reservation = inventory.reservation(delivery.reservation_id)
    reservation.require_version(expected_reservation_version)
    if (
        reservation.allocation != delivery.allocation
        or reservation.status != _RESERVATION_BY_DELIVERY_STATUS[delivery.status]
    ):
        raise DomainError("delivery and reservation snapshots disagree")
    updated_inventory = inventory.transition_reservation(
        reservation.id,
        _RESERVATION_BY_DELIVERY_STATUS[updated_delivery.status],
        expected_version=expected_inventory_version,
        expected_reservation_version=expected_reservation_version,
        at=at,
    )
    return updated_delivery, updated_inventory


class DeliveryRoute(Entity):
    vehicle: Vehicle
    deliveries: tuple[Delivery, ...]

    @property
    def load_grams(self) -> int:
        return sum(delivery.load_grams for delivery in self.deliveries)

    @model_validator(mode="after")
    def _validate_manifest(self) -> Self:
        if not self.deliveries:
            raise ValueError("a delivery route must have at least one delivery")
        if len({d.id for d in self.deliveries}) != len(self.deliveries):
            raise ValueError("duplicate delivery on route")
        if len({d.reservation_id for d in self.deliveries}) != len(self.deliveries):
            raise ValueError("duplicate reservation on route")
        if self.load_grams > self.vehicle.capacity_grams:
            raise ValueError("route exceeds vehicle capacity in grams")
        return self


class PlanStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    ACTIVE = "active"
    COMPLETED = "completed"
    SUPERSEDED = "superseded"
    CANCELLED = "cancelled"


_PLAN_TRANSITIONS = {
    PlanStatus.DRAFT: {PlanStatus.APPROVED, PlanStatus.CANCELLED},
    PlanStatus.APPROVED: {PlanStatus.ACTIVE, PlanStatus.CANCELLED},
    PlanStatus.ACTIVE: {PlanStatus.COMPLETED, PlanStatus.SUPERSEDED},
}


class OptimizationPlan(Aggregate):
    status: PlanStatus = PlanStatus.DRAFT
    routes: tuple[DeliveryRoute, ...] = ()

    @model_validator(mode="after")
    def _validate_routes(self) -> Self:
        if len({route.id for route in self.routes}) != len(self.routes):
            raise ValueError("duplicate route in plan")
        deliveries = [delivery for route in self.routes for delivery in route.deliveries]
        if len({delivery.id for delivery in deliveries}) != len(deliveries):
            raise ValueError("duplicate delivery in plan")
        if len({delivery.reservation_id for delivery in deliveries}) != len(deliveries):
            raise ValueError("duplicate reservation in plan")
        return self

    def transition(self, status: PlanStatus, *, expected_version: int, at: UtcTimestamp) -> Self:
        self.require_version(expected_version)
        if status not in _PLAN_TRANSITIONS.get(self.status, set()):
            raise DomainError(f"invalid plan transition: {self.status} -> {status}")
        return self._evolve(status=status, expected_version=expected_version, at=at)
