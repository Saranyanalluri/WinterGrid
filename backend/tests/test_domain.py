from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.delivery import (
    Delivery,
    DeliveryRoute,
    DeliveryStatus,
    OptimizationPlan,
    PlanStatus,
    Vehicle,
    Volunteer,
    VolunteerAvailability,
    transition_delivery,
)
from wintergrid.domain.inventory import Inventory, ReservationStatus, release_cancelled_allocation
from wintergrid.domain.resources import (
    Allocation,
    CollectionCenter,
    ResourceDemand,
    ResourceType,
    Shelter,
)

NOW = datetime(2026, 12, 17, 5, tzinfo=UTC)
LATER = NOW + timedelta(minutes=1)
TIMES = {"created_at": NOW, "updated_at": NOW}


@pytest.fixture
def demand():
    return ResourceDemand(
        id="demand-1", shelter_id="shelter-1", resource_id="blanket", requested_quantity=5, **TIMES
    )


@pytest.fixture
def allocation():
    return Allocation(
        id="allocation-1",
        demand_id="demand-1",
        shelter_id="shelter-1",
        collection_center_id="center-1",
        resource_id="blanket",
        quantity=3,
        created_at=NOW,
    )


@pytest.fixture
def inventory():
    return Inventory(
        id="inventory-1",
        collection_center_id="center-1",
        resource_id="blanket",
        received_quantity=5,
        **TIMES,
    )


@pytest.fixture
def committed_demand(demand, allocation):
    return demand.allocate(allocation, expected_version=1, at=LATER)


@pytest.fixture
def reserved_inventory(inventory, committed_demand):
    return inventory.reserve(
        "reservation-1",
        committed_demand,
        "allocation-1",
        expected_version=1,
        expected_demand_version=2,
        at=LATER,
    )


@pytest.fixture
def delivery(allocation):
    return Delivery(
        id="delivery-1",
        reservation_id="reservation-1",
        allocation=allocation,
        resource=ResourceType(
            id="blanket", name="Blanket", unit="item", grams_per_unit=400, created_at=NOW
        ),
        **TIMES,
    )


def assert_balance(inventory, available, reserved, in_transit, delivered):
    assert inventory.balance.model_dump() == {
        "available": available,
        "reserved": reserved,
        "in_transit": in_transit,
        "delivered": delivered,
    }
    assert available + reserved + in_transit + delivered == inventory.received_quantity


@pytest.mark.parametrize("entity", [Shelter, CollectionCenter])
def test_location_ids_coordinates_and_utc_round_trip(entity):
    location = entity(
        id="location-1",
        name="Delhi",
        latitude_deg=28.6139,
        longitude_deg=77.2090,
        created_at="2026-12-17T10:30:00+05:30",
        updated_at=NOW,
    )
    assert location.created_at == NOW
    assert location.created_at.tzinfo is UTC
    assert entity.model_validate_json(location.model_dump_json()) == location


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", ""),
        ("id", "New Delhi"),
        ("id", "x" * 65),
        ("latitude_deg", 90.1),
        ("longitude_deg", -180.1),
        ("latitude_deg", True),
        ("created_at", datetime(2026, 12, 17)),
        ("created_at", 1797483600),
        ("updated_at", NOW - timedelta(seconds=1)),
        ("version", 0),
        ("version", True),
    ],
)
def test_rejects_invalid_location_snapshot(field, value):
    data = {"id": "shelter-1", "name": "Shelter", "latitude_deg": 28, "longitude_deg": 77, **TIMES}
    with pytest.raises(ValidationError):
        Shelter.model_validate({**data, field: value})


@pytest.mark.parametrize("quantity", [-1, 1.5, "2", True])
def test_demand_rejects_non_integer_or_negative_quantity(demand, quantity):
    with pytest.raises(ValidationError):
        demand.revise_quantity(quantity, expected_version=1, at=LATER)


def test_zero_demand_and_exact_allocation(demand, allocation):
    assert demand.revise_quantity(0, expected_version=1, at=LATER).outstanding_quantity == 0
    exact = Allocation.model_validate({**allocation.model_dump(), "quantity": 5})
    updated = demand.allocate(exact, expected_version=1, at=LATER)
    assert demand.outstanding_quantity == 5
    assert updated.outstanding_quantity == 0
    assert updated.version == 2


def test_rejects_excess_duplicate_and_foreign_allocations(committed_demand, allocation):
    with pytest.raises(ValidationError, match="duplicate allocation"):
        committed_demand.allocate(allocation, expected_version=2, at=LATER)
    with pytest.raises(ValidationError, match="outstanding demand"):
        committed_demand.allocate(
            Allocation.model_validate({**allocation.model_dump(), "id": "allocation-2"}),
            expected_version=2,
            at=LATER,
        )
    with pytest.raises(ValidationError, match="does not belong"):
        committed_demand.allocate(
            Allocation.model_validate(
                {**allocation.model_dump(), "id": "allocation-3", "resource_id": "socks"}
            ),
            expected_version=2,
            at=LATER,
        )
    with pytest.raises(ValidationError, match="outstanding demand"):
        committed_demand.revise_quantity(2, expected_version=2, at=LATER)


@pytest.mark.parametrize("quantity", [0, -1, 1.5, "2", True])
def test_allocation_requires_positive_integer(allocation, quantity):
    with pytest.raises(ValidationError):
        Allocation.model_validate({**allocation.model_dump(), "quantity": quantity})


def test_stale_demand_and_backwards_command_time(committed_demand, allocation):
    with pytest.raises(StaleVersionError):
        committed_demand.allocate(allocation, expected_version=1, at=LATER)
    with pytest.raises(DomainError, match="timestamp precedes"):
        committed_demand.revise_quantity(4, expected_version=2, at=NOW)


def test_inventory_conservation_through_delivery(reserved_inventory, delivery):
    assert_balance(reserved_inventory, 2, 3, 0, 0)
    assert Inventory.model_validate_json(reserved_inventory.model_dump_json()) == reserved_inventory
    collected, transit = transition_delivery(
        delivery,
        reserved_inventory,
        DeliveryStatus.IN_TRANSIT,
        expected_delivery_version=1,
        expected_inventory_version=2,
        expected_reservation_version=1,
        at=LATER,
    )
    assert_balance(transit, 2, 0, 3, 0)
    assert collected.version == 2
    completed, fulfilled = transition_delivery(
        collected,
        transit,
        DeliveryStatus.COMPLETED,
        expected_delivery_version=2,
        expected_inventory_version=3,
        expected_reservation_version=2,
        at=LATER,
    )
    assert_balance(fulfilled, 2, 0, 0, 3)
    assert_balance(reserved_inventory, 2, 3, 0, 0)
    assert fulfilled.reservation("reservation-1").version == 3
    assert completed.completed_at == LATER
    assert completed.version == 3
    with pytest.raises(ValidationError, match="frozen"):
        completed.status = DeliveryStatus.PLANNED
    with pytest.raises(ValidationError, match="frozen"):
        completed.allocation.quantity = 1
    for status in DeliveryStatus:
        with pytest.raises(DomainError, match="invalid delivery transition"):
            transition_delivery(
                completed,
                fulfilled,
                status,
                expected_delivery_version=3,
                expected_inventory_version=4,
                expected_reservation_version=3,
                at=LATER,
            )


def test_cancelled_reservation_releases_stock_once(reserved_inventory, committed_demand, delivery):
    cancelled, released = transition_delivery(
        delivery,
        reserved_inventory,
        DeliveryStatus.CANCELLED,
        expected_delivery_version=1,
        expected_inventory_version=2,
        expected_reservation_version=1,
        at=LATER,
    )
    assert cancelled.status == DeliveryStatus.CANCELLED
    assert_balance(released, 5, 0, 0, 0)
    for status in ReservationStatus:
        with pytest.raises(DomainError, match="invalid reservation transition"):
            released.transition_reservation(
                "reservation-1",
                status,
                expected_version=3,
                expected_reservation_version=2,
                at=LATER,
            )
    with pytest.raises(ValidationError, match="already has a reservation"):
        released.reserve(
            "reservation-2",
            committed_demand,
            "allocation-1",
            expected_version=3,
            expected_demand_version=2,
            at=LATER,
        )
    reopened = release_cancelled_allocation(
        committed_demand,
        released,
        "reservation-1",
        expected_inventory_version=3,
        expected_demand_version=2,
        at=LATER,
    )
    assert reopened.outstanding_quantity == 5
    assert reopened.released_allocation_ids == ("allocation-1",)
    with pytest.raises(DomainError, match="not an active commitment"):
        release_cancelled_allocation(
            reopened,
            released,
            "reservation-1",
            expected_inventory_version=3,
            expected_demand_version=3,
            at=LATER,
        )
    with pytest.raises(ValidationError, match="duplicate allocation"):
        reopened.allocate(delivery.allocation, expected_version=3, at=LATER)
    with pytest.raises(DomainError, match="only reopen after"):
        release_cancelled_allocation(
            committed_demand,
            reserved_inventory,
            "reservation-1",
            expected_inventory_version=2,
            expected_demand_version=2,
            at=LATER,
        )


def test_collected_stock_cannot_be_released_or_reserved_again(
    reserved_inventory,
    committed_demand,
    demand,
    allocation,
):
    transit = reserved_inventory.transition_reservation(
        "reservation-1",
        ReservationStatus.IN_TRANSIT,
        expected_version=2,
        expected_reservation_version=1,
        at=LATER,
    )
    with pytest.raises(DomainError, match="invalid reservation transition"):
        transit.transition_reservation(
            "reservation-1",
            ReservationStatus.CANCELLED,
            expected_version=3,
            expected_reservation_version=2,
            at=LATER,
        )
    another = Allocation.model_validate({**allocation.model_dump(), "id": "allocation-2"})
    new_demand = demand.allocate(another, expected_version=1, at=LATER)
    with pytest.raises(ValidationError, match="exceeds received stock"):
        transit.reserve(
            "reservation-2",
            new_demand,
            "allocation-2",
            expected_version=3,
            expected_demand_version=2,
            at=LATER,
        )
    assert_balance(transit, 2, 0, 3, 0)
    with pytest.raises(ValidationError, match="duplicate reservation ID"):
        reserved_inventory.reserve(
            "reservation-1",
            committed_demand,
            "allocation-1",
            expected_version=2,
            expected_demand_version=2,
            at=LATER,
        )


def test_exact_stock_reservation_and_receipt(inventory, committed_demand):
    exact = Inventory.model_validate({**inventory.model_dump(), "received_quantity": 3})
    reserved = exact.reserve(
        "reservation-1",
        committed_demand,
        "allocation-1",
        expected_version=1,
        expected_demand_version=2,
        at=LATER,
    )
    assert_balance(reserved, 0, 3, 0, 0)
    assert_balance(reserved.receive(2, expected_version=2, at=LATER), 2, 3, 0, 0)
    with pytest.raises(ValidationError, match="exceeds received stock"):
        Inventory.model_validate({**reserved.model_dump(), "received_quantity": 2})
    with pytest.raises(DomainError, match="active demand allocation"):
        inventory.reserve(
            "reservation-1",
            committed_demand,
            "missing",
            expected_version=1,
            expected_demand_version=2,
            at=LATER,
        )


@pytest.mark.parametrize("quantity", [0, -1, True, "2", 1.2])
def test_receipts_require_positive_integer(inventory, quantity):
    with pytest.raises(DomainError):
        inventory.receive(quantity, expected_version=1, at=LATER)


def test_rejects_foreign_stock_and_stale_demand(inventory, committed_demand):
    foreign = Inventory.model_validate({**inventory.model_dump(), "resource_id": "socks"})
    with pytest.raises(ValidationError, match="does not belong"):
        foreign.reserve(
            "reservation-1",
            committed_demand,
            "allocation-1",
            expected_version=1,
            expected_demand_version=2,
            at=LATER,
        )
    with pytest.raises(StaleVersionError):
        inventory.reserve(
            "reservation-1",
            committed_demand,
            "allocation-1",
            expected_version=1,
            expected_demand_version=1,
            at=LATER,
        )


@pytest.mark.parametrize(
    ("delivery_version", "inventory_version", "reservation_version"),
    [(0, 2, 1), (1, 1, 1), (1, 2, 0)],
)
def test_delivery_rejects_each_stale_version(
    reserved_inventory,
    delivery,
    delivery_version,
    inventory_version,
    reservation_version,
):
    with pytest.raises(StaleVersionError):
        transition_delivery(
            delivery,
            reserved_inventory,
            DeliveryStatus.IN_TRANSIT,
            expected_delivery_version=delivery_version,
            expected_inventory_version=inventory_version,
            expected_reservation_version=reservation_version,
            at=LATER,
        )
    assert_balance(reserved_inventory, 2, 3, 0, 0)


def test_invalid_delivery_lifecycle_and_mismatched_reservation(reserved_inventory, delivery):
    with pytest.raises(DomainError, match="invalid delivery transition"):
        transition_delivery(
            delivery,
            reserved_inventory,
            DeliveryStatus.COMPLETED,
            expected_delivery_version=1,
            expected_inventory_version=2,
            expected_reservation_version=1,
            at=LATER,
        )
    mismatch = Delivery.model_validate(
        {**delivery.model_dump(), "allocation": {**delivery.allocation.model_dump(), "quantity": 2}}
    )
    with pytest.raises(DomainError, match="snapshots disagree"):
        transition_delivery(
            mismatch,
            reserved_inventory,
            DeliveryStatus.IN_TRANSIT,
            expected_delivery_version=1,
            expected_inventory_version=2,
            expected_reservation_version=1,
            at=LATER,
        )
    with pytest.raises(ValidationError, match="completion timestamp"):
        Delivery.model_validate({**delivery.model_dump(), "status": DeliveryStatus.COMPLETED})
    with pytest.raises(DomainError, match="invalid reservation transition"):
        reserved_inventory.transition_reservation(
            "reservation-1",
            ReservationStatus.DELIVERED,
            expected_version=2,
            expected_reservation_version=1,
            at=LATER,
        )


def test_volunteer_assignment_lifecycle_and_duplicate_prevention():
    volunteer = Volunteer(id="volunteer-1", name="Volunteer", **TIMES)
    assigned = volunteer.transition(
        VolunteerAvailability.ASSIGNED, delivery_id="delivery-1", expected_version=1, at=LATER
    )
    assert assigned.active_delivery_id == "delivery-1"
    for delivery_id in ("delivery-1", "delivery-2"):
        with pytest.raises(DomainError, match="invalid volunteer transition"):
            assigned.transition(
                VolunteerAvailability.ASSIGNED,
                delivery_id=delivery_id,
                expected_version=2,
                at=LATER,
            )
    with pytest.raises(DomainError, match="identify the active delivery"):
        assigned.transition(
            VolunteerAvailability.AVAILABLE, delivery_id="delivery-2", expected_version=2, at=LATER
        )
    with pytest.raises(StaleVersionError):
        assigned.transition(
            VolunteerAvailability.AVAILABLE, delivery_id="delivery-1", expected_version=1, at=LATER
        )
    unavailable = assigned.transition(
        VolunteerAvailability.UNAVAILABLE, delivery_id="delivery-1", expected_version=2, at=LATER
    )
    assert unavailable.active_delivery_id is None
    with pytest.raises(DomainError, match="invalid volunteer transition"):
        unavailable.transition(
            VolunteerAvailability.ASSIGNED, delivery_id="delivery-2", expected_version=3, at=LATER
        )
    assert (
        unavailable.transition(
            VolunteerAvailability.AVAILABLE, expected_version=3, at=LATER
        ).availability
        == VolunteerAvailability.AVAILABLE
    )
    with pytest.raises(ValidationError, match="active delivery"):
        volunteer.transition(VolunteerAvailability.ASSIGNED, expected_version=1, at=LATER)


def test_vehicle_exact_capacity_duplicate_manifests_and_total_overload(delivery):
    vehicle = Vehicle(id="van-1", name="Van", capacity_grams=1200, **TIMES)
    route = DeliveryRoute(id="route-1", created_at=NOW, vehicle=vehicle, deliveries=(delivery,))
    assert route.load_grams == 1200
    second = Delivery.model_validate(
        {**delivery.model_dump(), "id": "delivery-2", "reservation_id": "reservation-2"}
    )
    with pytest.raises(ValidationError, match="exceeds vehicle capacity"):
        DeliveryRoute(id="route-2", created_at=NOW, vehicle=vehicle, deliveries=(delivery, second))
    with pytest.raises(ValidationError, match="duplicate delivery on route"):
        DeliveryRoute(
            id="route-2", created_at=NOW, vehicle=vehicle, deliveries=(delivery, delivery)
        )
    with pytest.raises(ValidationError, match="duplicate delivery in plan"):
        OptimizationPlan(
            id="plan-1",
            routes=(
                route,
                DeliveryRoute(
                    id="route-2", created_at=NOW, vehicle=vehicle, deliveries=(delivery,)
                ),
            ),
            **TIMES,
        )
    with pytest.raises(ValidationError):
        Vehicle(id="van-1", name="Van", capacity_grams=0, **TIMES)


def test_optimization_plan_lifecycle_and_terminal_states():
    plan = OptimizationPlan(id="plan-1", **TIMES)
    with pytest.raises(DomainError, match="invalid plan transition"):
        plan.transition(PlanStatus.ACTIVE, expected_version=1, at=LATER)
    approved = plan.transition(PlanStatus.APPROVED, expected_version=1, at=LATER)
    with pytest.raises(StaleVersionError):
        approved.transition(PlanStatus.ACTIVE, expected_version=1, at=LATER)
    active = approved.transition(PlanStatus.ACTIVE, expected_version=2, at=LATER)
    completed = active.transition(PlanStatus.COMPLETED, expected_version=3, at=LATER)
    superseded = active.transition(PlanStatus.SUPERSEDED, expected_version=3, at=LATER)
    cancelled = plan.transition(PlanStatus.CANCELLED, expected_version=1, at=LATER)
    assert completed.version == 4
    for terminal in (completed, superseded, cancelled):
        with pytest.raises(DomainError, match="invalid plan transition"):
            terminal.transition(PlanStatus.DRAFT, expected_version=terminal.version, at=LATER)
