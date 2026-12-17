"""Conserved stock accounting and reservation lifecycle."""

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from .common import Aggregate, DomainError, Id, Quantity, Snapshot, UtcTimestamp
from .resources import Allocation, ResourceDemand


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


_RESERVATION_TRANSITIONS = {
    ReservationStatus.RESERVED: {ReservationStatus.IN_TRANSIT, ReservationStatus.CANCELLED},
    ReservationStatus.IN_TRANSIT: {ReservationStatus.DELIVERED},
}


class Reservation(Aggregate):
    inventory_id: Id
    allocation: Allocation
    status: ReservationStatus = ReservationStatus.RESERVED

    def _transition(
        self, status: ReservationStatus, *, expected_version: int, at: UtcTimestamp
    ) -> Self:
        self.require_version(expected_version)
        if status not in _RESERVATION_TRANSITIONS.get(self.status, set()):
            raise DomainError(f"invalid reservation transition: {self.status} -> {status}")
        return self._evolve(status=status, expected_version=expected_version, at=at)


class InventoryBalance(Snapshot):
    available: Quantity
    reserved: Quantity
    in_transit: Quantity
    delivered: Quantity


class Inventory(Aggregate):
    collection_center_id: Id
    resource_id: Id
    received_quantity: Quantity = 0
    reservations: tuple[Reservation, ...] = ()

    @property
    def balance(self) -> InventoryBalance:
        quantities = dict.fromkeys(ReservationStatus, 0)
        for reservation in self.reservations:
            quantities[reservation.status] += reservation.allocation.quantity
        reserved = quantities[ReservationStatus.RESERVED]
        in_transit = quantities[ReservationStatus.IN_TRANSIT]
        delivered = quantities[ReservationStatus.DELIVERED]
        return InventoryBalance(
            available=self.received_quantity - reserved - in_transit - delivered,
            reserved=reserved,
            in_transit=in_transit,
            delivered=delivered,
        )

    @model_validator(mode="after")
    def _validate_ledger(self) -> Self:
        if len({reservation.id for reservation in self.reservations}) != len(self.reservations):
            raise ValueError("duplicate reservation ID")
        if len({r.allocation.id for r in self.reservations}) != len(self.reservations):
            raise ValueError("allocation already has a reservation in this inventory")
        for reservation in self.reservations:
            allocation = reservation.allocation
            if (
                reservation.inventory_id != self.id
                or allocation.resource_id != self.resource_id
                or allocation.collection_center_id != self.collection_center_id
            ):
                raise ValueError("reservation does not belong to this inventory")
        if self._committed_quantity() > self.received_quantity:
            raise ValueError("reservation ledger exceeds received stock")
        return self

    def _committed_quantity(self) -> int:
        return sum(
            reservation.allocation.quantity
            for reservation in self.reservations
            if reservation.status != ReservationStatus.CANCELLED
        )

    def reservation(self, reservation_id: Id) -> Reservation:
        for reservation in self.reservations:
            if reservation.id == reservation_id:
                return reservation
        raise DomainError(f"unknown reservation: {reservation_id}")

    def receive(self, quantity: int, *, expected_version: int, at: UtcTimestamp) -> Self:
        self.require_version(expected_version)
        if type(quantity) is not int or quantity <= 0:
            raise DomainError("received quantity must be a positive integer")
        return self._evolve(
            received_quantity=self.received_quantity + quantity,
            expected_version=expected_version,
            at=at,
        )

    def reserve(
        self,
        reservation_id: Id,
        demand: ResourceDemand,
        allocation_id: Id,
        *,
        expected_version: int,
        expected_demand_version: int,
        at: UtcTimestamp,
    ) -> Self:
        self.require_version(expected_version)
        demand.require_version(expected_demand_version)
        allocation = next((item for item in demand.allocations if item.id == allocation_id), None)
        if allocation is None:
            raise DomainError("reservation requires an active demand allocation")
        reservation = Reservation(
            id=reservation_id,
            inventory_id=self.id,
            allocation=allocation,
            created_at=at,
            updated_at=at,
        )
        return self._evolve(
            reservations=(*self.reservations, reservation), expected_version=expected_version, at=at
        )

    def transition_reservation(
        self,
        reservation_id: Id,
        status: ReservationStatus,
        *,
        expected_version: int,
        expected_reservation_version: int,
        at: UtcTimestamp,
    ) -> Self:
        self.require_version(expected_version)
        reservation = self.reservation(reservation_id)._transition(
            status, expected_version=expected_reservation_version, at=at
        )
        return self._evolve(
            reservations=tuple(
                reservation if item.id == reservation_id else item for item in self.reservations
            ),
            expected_version=expected_version,
            at=at,
        )


def release_cancelled_allocation(
    demand: ResourceDemand,
    inventory: Inventory,
    reservation_id: Id,
    *,
    expected_demand_version: int,
    expected_inventory_version: int,
    at: UtcTimestamp,
) -> ResourceDemand:
    """Reopen demand after the associated reservation has released its stock."""
    demand.require_version(expected_demand_version)
    inventory.require_version(expected_inventory_version)
    reservation = inventory.reservation(reservation_id)
    if reservation.status != ReservationStatus.CANCELLED:
        raise DomainError("demand can only reopen after reservation cancellation")
    return demand._release_allocation(
        reservation.allocation, expected_version=expected_demand_version, at=at
    )
