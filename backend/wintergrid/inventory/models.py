"""Persistent batch, command, receipt, and audit contracts."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from wintergrid.domain.common import (
    Aggregate,
    Id,
    PositiveQuantity,
    Quantity,
    Snapshot,
    UtcTimestamp,
    Version,
)
from wintergrid.domain.inventory import InventoryBalance
from wintergrid.domain.resources import Allocation


class BatchStatus(StrEnum):
    RESERVED = "reserved"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class ReservationBatch(Aggregate):
    allocations: Annotated[tuple[Allocation, ...], Field(min_length=1)]
    expires_at: UtcTimestamp
    status: BatchStatus = BatchStatus.RESERVED

    @model_validator(mode="after")
    def _validate_batch(self) -> Self:
        if self.expires_at <= self.created_at:
            raise ValueError("reservation expiration must follow creation")
        if len({allocation.id for allocation in self.allocations}) != len(self.allocations):
            raise ValueError("duplicate allocation ID in reservation batch")
        return self


class Command(Snapshot):
    operation_id: Id
    at: UtcTimestamp


class ReservationLine(Snapshot):
    allocation: Allocation
    expected_inventory_version: Version | None = None
    expected_demand_version: Version | None = None


class Reserve(Command):
    kind: Literal["reserve"] = "reserve"
    batch_id: Id
    expires_at: UtcTimestamp
    lines: Annotated[tuple[ReservationLine, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _validate_request(self) -> Self:
        if self.expires_at <= self.at:
            raise ValueError("reservation expiration must follow command time")
        if len({line.allocation.id for line in self.lines}) != len(self.lines):
            raise ValueError("duplicate allocation ID in reservation")
        return self


class TransitionKind(StrEnum):
    CANCEL = "cancel"
    EXPIRE = "expire"
    COLLECT = "collect"
    DELIVER = "deliver"


class Transition(Command):
    kind: TransitionKind
    batch_id: Id
    expected_batch_version: Version | None = None


class Receive(Command):
    kind: Literal["receive"] = "receive"
    collection_center_id: Id
    resource_id: Id
    quantity: PositiveQuantity
    expected_inventory_version: Version | None = None


class Revision(Snapshot):
    key: str
    version: Version


class Receipt(Snapshot):
    operation_id: Id
    kind: str
    batch_id: Id | None = None
    batch_status: BatchStatus | None = None
    revisions: tuple[Revision, ...]


class Operation(Snapshot):
    fingerprint: str
    receipt: Receipt | None = None


class AuditEntry(Snapshot):
    operation_id: Id
    kind: str
    inventory_id: Id
    collection_center_id: Id
    resource_id: Id
    batch_id: Id | None = None
    at: UtcTimestamp
    recorded_at: UtcTimestamp
    previous_version: Version
    version: Version
    received_before: Quantity
    received_after: Quantity
    before: InventoryBalance
    after: InventoryBalance


class ExpirationResult(Snapshot):
    expired: tuple[Id, ...]
    skipped: tuple[Id, ...]
    pending: tuple[Id, ...]
