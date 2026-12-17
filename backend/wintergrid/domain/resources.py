"""Resource catalog and demand commitments."""

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, model_validator

from .common import (
    Aggregate,
    DomainError,
    Entity,
    Id,
    Label,
    PositiveQuantity,
    Quantity,
    UtcTimestamp,
)

Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]


class Shelter(Aggregate):
    name: Label
    latitude_deg: Latitude
    longitude_deg: Longitude


class CollectionCenter(Aggregate):
    name: Label
    latitude_deg: Latitude
    longitude_deg: Longitude


class ResourceUnit(StrEnum):
    ITEM = "item"
    KIT = "kit"
    PACK = "pack"


class ResourceType(Entity):
    name: Label
    unit: ResourceUnit
    grams_per_unit: PositiveQuantity


class Allocation(Entity):
    demand_id: Id
    shelter_id: Id
    collection_center_id: Id
    resource_id: Id
    quantity: PositiveQuantity


class ResourceDemand(Aggregate):
    shelter_id: Id
    resource_id: Id
    requested_quantity: Quantity
    allocations: tuple[Allocation, ...] = ()
    released_allocation_ids: tuple[Id, ...] = ()

    @property
    def outstanding_quantity(self) -> int:
        return self.requested_quantity - sum(allocation.quantity for allocation in self.allocations)

    @model_validator(mode="after")
    def _validate_allocations(self) -> Self:
        allocation_ids = [allocation.id for allocation in self.allocations]
        allocation_ids.extend(self.released_allocation_ids)
        if len(set(allocation_ids)) != len(allocation_ids):
            raise ValueError("duplicate allocation ID")
        for allocation in self.allocations:
            if (allocation.demand_id, allocation.shelter_id, allocation.resource_id) != (
                self.id,
                self.shelter_id,
                self.resource_id,
            ):
                raise ValueError("allocation does not belong to this demand")
        if self.outstanding_quantity < 0:
            raise ValueError("allocation exceeds outstanding demand")
        return self

    def allocate(self, allocation: Allocation, *, expected_version: int, at: UtcTimestamp) -> Self:
        return self._evolve(
            allocations=(*self.allocations, allocation), expected_version=expected_version, at=at
        )

    def revise_quantity(self, quantity: int, *, expected_version: int, at: UtcTimestamp) -> Self:
        return self._evolve(requested_quantity=quantity, expected_version=expected_version, at=at)

    def _release_allocation(
        self, allocation: Allocation, *, expected_version: int, at: UtcTimestamp
    ) -> Self:
        """Drop a cancelled commitment after the inventory checks."""
        self.require_version(expected_version)
        if allocation not in self.allocations:
            raise DomainError("allocation is not an active commitment for this demand")
        return self._evolve(
            allocations=tuple(current for current in self.allocations if current != allocation),
            released_allocation_ids=(*self.released_allocation_ids, allocation.id),
            expected_version=expected_version,
            at=at,
        )
