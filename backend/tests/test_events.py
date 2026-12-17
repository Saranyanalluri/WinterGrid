from datetime import UTC

import pytest
from pydantic import ValidationError
from wintergrid.domain.events import (
    DOMAIN_EVENT_ADAPTER,
    DeliveryCompleted,
    DemandChanged,
    DisruptionEvent,
    InventoryChanged,
    ReplanningRequested,
    VolunteerCancelled,
)

ENVELOPE = {
    "event_id": "event-1",
    "schema_version": 1,
    "aggregate_id": "aggregate-1",
    "aggregate_version": 2,
    "timestamp": "2026-12-17T10:30:00+05:30",
    "correlation_id": "correlation-1",
}
DEMAND = {
    "shelter_id": "shelter-1",
    "resource_id": "blanket",
    "requested_quantity": 5,
    "outstanding_quantity": 2,
}
INVENTORY = {
    "collection_center_id": "center-1",
    "resource_id": "blanket",
    "quantity": 3,
    "change": "reserved",
    "reservation_id": "reservation-1",
    "balance": {"available": 2, "reserved": 3, "in_transit": 0, "delivered": 0},
}
DISRUPTION = {
    "kind": "road_closure",
    "source": "synthetic",
    "observed_at": "2026-12-17T05:00:00Z",
    "description": "Synthetic road closure in Delhi",
}


@pytest.mark.parametrize(
    ("event_type", "payload", "expected"),
    [
        ("demand.changed", DEMAND, DemandChanged),
        ("inventory.changed", INVENTORY, InventoryChanged),
        (
            "volunteer.cancelled",
            {"delivery_id": "delivery-1", "reason": "Volunteer withdrew"},
            VolunteerCancelled,
        ),
        (
            "delivery.completed",
            {
                "reservation_id": "reservation-1",
                "shelter_id": "shelter-1",
                "resource_id": "blanket",
                "quantity": 3,
            },
            DeliveryCompleted,
        ),
        (
            "replanning.requested",
            {"trigger_event_id": "event-2", "reason": "Demand changed"},
            ReplanningRequested,
        ),
        ("disruption.recorded", DISRUPTION, DisruptionEvent),
    ],
)
def test_event_contracts_round_trip(event_type, payload, expected):
    event = DOMAIN_EVENT_ADAPTER.validate_python(
        {**ENVELOPE, "event_type": event_type, "payload": payload}
    )
    assert isinstance(event, expected)
    assert event.timestamp.tzinfo is UTC
    assert event.timestamp.isoformat() == "2026-12-17T05:00:00+00:00"
    assert DOMAIN_EVENT_ADAPTER.validate_json(DOMAIN_EVENT_ADAPTER.dump_json(event)) == event


@pytest.mark.parametrize(
    "updates",
    [
        {"event_type": "unknown"},
        {"event_type": "delivery.completed"},
        {"schema_version": 2},
        {"schema_version": True},
        {"schema_version": "1"},
        {"aggregate_version": 0},
        {"aggregate_version": "2"},
        {"event_id": "INVALID!"},
        {"correlation_id": ""},
        {"timestamp": "2026-12-17T10:30:00"},
        {"payload": {**DEMAND, "unexpected": True}},
        {"payload": {**DEMAND, "requested_quantity": -1}},
        {"payload": {**DEMAND, "outstanding_quantity": 6}},
    ],
)
def test_event_contract_rejects_invalid_envelope_or_payload(updates):
    with pytest.raises(ValidationError):
        DOMAIN_EVENT_ADAPTER.validate_python(
            {**ENVELOPE, "event_type": "demand.changed", "payload": DEMAND, **updates}
        )


@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("inventory.changed", {**INVENTORY, "reservation_id": None}),
        ("inventory.changed", {**INVENTORY, "change": "received"}),
        ("inventory.changed", {**INVENTORY, "quantity": 0}),
        (
            "inventory.changed",
            {**INVENTORY, "balance": {**INVENTORY["balance"], "available": -1}},
        ),
        ("disruption.recorded", {**DISRUPTION, "source": "external"}),
        ("disruption.recorded", {**DISRUPTION, "observed_at": "2026-12-17T05:01:00Z"}),
        ("replanning.requested", {"trigger_event_id": "event-1", "reason": "Cycle"}),
    ],
)
def test_event_contract_rejects_inconsistent_payload(event_type, payload):
    with pytest.raises(ValidationError):
        DOMAIN_EVENT_ADAPTER.validate_python(
            {**ENVELOPE, "event_type": event_type, "payload": payload}
        )


@pytest.mark.parametrize("field", ["event_type", "schema_version", "payload"])
def test_event_requires_wire_fields(field):
    data = {**ENVELOPE, "event_type": "demand.changed", "payload": DEMAND}
    del data[field]
    with pytest.raises(ValidationError):
        DOMAIN_EVENT_ADAPTER.validate_python(data)
