"""Versioned event envelopes and discriminated payload contracts."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, TypeAdapter, field_validator, model_validator

from .common import Id, Label, PositiveQuantity, Quantity, Snapshot, UtcTimestamp, Version
from .inventory import InventoryBalance


class EventEnvelope(Snapshot):
    event_id: Id
    schema_version: Literal[1]
    aggregate_id: Id
    aggregate_version: Version
    timestamp: UtcTimestamp
    correlation_id: Id

    @field_validator("schema_version", mode="before")
    @classmethod
    def _require_integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class DemandChangedPayload(Snapshot):
    shelter_id: Id
    resource_id: Id
    requested_quantity: Quantity
    outstanding_quantity: Quantity

    @model_validator(mode="after")
    def _validate_outstanding(self) -> Self:
        if self.outstanding_quantity > self.requested_quantity:
            raise ValueError("outstanding quantity exceeds requested quantity")
        return self


class DemandChanged(EventEnvelope):
    event_type: Literal["demand.changed"] = "demand.changed"
    payload: DemandChangedPayload


class InventoryChange(StrEnum):
    RECEIVED = "received"
    RESERVED = "reserved"
    COLLECTED = "collected"
    DELIVERED = "delivered"
    RELEASED = "released"


class InventoryChangedPayload(Snapshot):
    collection_center_id: Id
    resource_id: Id
    change: InventoryChange
    quantity: PositiveQuantity
    balance: InventoryBalance
    reservation_id: Id | None = None

    @model_validator(mode="after")
    def _validate_reservation(self) -> Self:
        if (self.change != InventoryChange.RECEIVED) != bool(self.reservation_id):
            raise ValueError("only reservation-related inventory changes have a reservation ID")
        return self


class InventoryChanged(EventEnvelope):
    event_type: Literal["inventory.changed"] = "inventory.changed"
    payload: InventoryChangedPayload


class VolunteerCancelledPayload(Snapshot):
    delivery_id: Id
    reason: Label


class VolunteerCancelled(EventEnvelope):
    event_type: Literal["volunteer.cancelled"] = "volunteer.cancelled"
    payload: VolunteerCancelledPayload


class DeliveryCompletedPayload(Snapshot):
    reservation_id: Id
    shelter_id: Id
    resource_id: Id
    quantity: PositiveQuantity


class DeliveryCompleted(EventEnvelope):
    event_type: Literal["delivery.completed"] = "delivery.completed"
    payload: DeliveryCompletedPayload


class ReplanningRequestedPayload(Snapshot):
    trigger_event_id: Id
    reason: Label


class ReplanningRequested(EventEnvelope):
    event_type: Literal["replanning.requested"] = "replanning.requested"
    payload: ReplanningRequestedPayload

    @model_validator(mode="after")
    def _validate_trigger(self) -> Self:
        if self.payload.trigger_event_id == self.event_id:
            raise ValueError("a replanning request cannot trigger itself")
        return self


class DisruptionKind(StrEnum):
    WEATHER = "weather"
    ROAD_CLOSURE = "road_closure"
    VOLUNTEER_CANCELLATION = "volunteer_cancellation"


class DisruptionSource(StrEnum):
    MANUAL = "manual"
    EXTERNAL = "external"
    SYNTHETIC = "synthetic"


class DisruptionPayload(Snapshot):
    kind: DisruptionKind
    source: DisruptionSource
    observed_at: UtcTimestamp
    description: Label
    source_reference: Label | None = None

    @model_validator(mode="after")
    def _validate_source(self) -> Self:
        if self.source == DisruptionSource.EXTERNAL and self.source_reference is None:
            raise ValueError("external disruptions require a source reference")
        return self


class DisruptionEvent(EventEnvelope):
    event_type: Literal["disruption.recorded"] = "disruption.recorded"
    payload: DisruptionPayload

    @model_validator(mode="after")
    def _validate_observed_at(self) -> Self:
        if self.payload.observed_at > self.timestamp:
            raise ValueError("disruption observation occurs after the event timestamp")
        return self


DomainEvent = Annotated[
    DemandChanged
    | InventoryChanged
    | VolunteerCancelled
    | DeliveryCompleted
    | ReplanningRequested
    | DisruptionEvent,
    Field(discriminator="event_type"),
]

DOMAIN_EVENT_ADAPTER = TypeAdapter(DomainEvent)
