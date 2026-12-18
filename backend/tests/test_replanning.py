import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pytest
from wintergrid.allocation import SolverConfig
from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.events import (
    DemandChanged,
    DemandChangedPayload,
    VolunteerCancelled,
    VolunteerCancelledPayload,
)
from wintergrid.inventory import InMemoryRepository, InventoryService, Transition, TransitionKind
from wintergrid.inventory.models import BatchStatus
from wintergrid.inventory.repository import AmbiguousWrite, StorageError
from wintergrid.inventory.settings import DynamoSettings
from wintergrid.replanning import ReplanningService
from wintergrid.replanning.benchmark import compare_preset, load_fixture, verify_inventory
from wintergrid.replanning.models import (
    Donation,
    DonationReceived,
    Mode,
    PlanningStatus,
    RequestOpened,
    ReservationReleased,
    TravelChanged,
    TravelLeg,
    UrgencyChanged,
    VolunteerUnavailable,
)
from wintergrid.replanning.planning import validate_replacement
from wintergrid.replanning.store import StagedRepository
from wintergrid.routing import RoutingConfig
from wintergrid.scenarios import Preset, generate
from wintergrid.scenarios.schema import PrioritizedDemand, Urgency


def test_benchmark_replays_one_initial_snapshot():
    report = compare_preset(Preset.SMALL, 42, lambda: (InMemoryRepository(), lambda: None))
    incremental, full, static = (report["results"][mode.value] for mode in Mode)
    assert incremental["before"] == full["before"] == static["before"]
    assert incremental["event_id"] == full["event_id"] == static["event_id"]
    assert incremental["new_version"] > static["new_version"]
    assert all(row["inventory"]["consistent"] for row in report["results"].values())


@pytest.fixture(
    params=[
        pytest.param("memory", id="memory"),
        pytest.param("local", marks=pytest.mark.dynamodb_local, id="dynamodb-local"),
    ]
)
def repository(request):
    if request.param == "memory":
        yield InMemoryRepository()
        return
    if os.getenv("WINTERGRID_RUN_DYNAMODB_TESTS") != "1":
        pytest.skip("set WINTERGRID_RUN_DYNAMODB_TESTS=1")
    from wintergrid.inventory.dynamo import DynamoRepository

    settings = DynamoSettings.from_env()
    if settings.mode != "local":
        pytest.fail("integration tests require DynamoDB Local")
    repo = DynamoRepository(replace(settings, table=f"wintergrid-p6-test-{uuid4().hex}"))
    repo.initialize_local_table()
    try:
        yield repo
    finally:
        repo.client.delete_table(TableName=repo.table)


@pytest.fixture
def service(repository):
    scenario = generate(Preset.SMALL, 42)
    load_fixture(repository, scenario)
    service = ReplanningService(
        repository, scenario, "test", routing_config=RoutingConfig(time_limit_seconds=0.35)
    )
    service.initialize()
    return service


def envelope(service, event_id, aggregate_id, version=1, *, at=None):
    return dict(
        event_id=event_id,
        aggregate_id=aggregate_id,
        aggregate_version=version,
        schema_version=1,
        correlation_id="test-case",
        timestamp=at or service.scenario.metadata.as_of,
    )


def seed_plan(service):
    target = service.scenario.demands[0].request
    result = service.process(
        UrgencyChanged(
            **envelope(service, "seed", target.id),
            payload=Urgency.CRITICAL,
        )
    )
    assert result.new_version == 2, result
    _, plan = service.snapshot()
    assert plan.routes
    return plan.routes[0]


def assert_conservation(service):
    assert verify_inventory(service.repository)["consistent"]


def test_volunteer_cancellation_replans_only_uncollected(service):
    route = seed_plan(service)
    booking = route.bookings[0]
    event = VolunteerCancelled(
        **envelope(service, "volunteer-cancel", route.route.volunteer_id),
        payload=VolunteerCancelledPayload(delivery_id=booking.allocation.id, reason="withdrawal"),
    )
    result = service.process(event)
    assert result.previous_version == 2 and result.new_version == 3, result
    assert route.route.vehicle_id in result.affected_vehicles
    inventory = InventoryService(service.repository)
    assert inventory.batch(booking.batch_id).status is BatchStatus.CANCELLED
    assert service.process(event) == result
    assert len(service.audit()) == 2
    assert_conservation(service)


@pytest.mark.parametrize("completed", [False, True])
def test_in_transit_and_completed_preserved(service, completed):
    route = seed_plan(service)
    booking = route.bookings[0]
    inventory = InventoryService(service.repository)
    for kind in (
        [TransitionKind.COLLECT, TransitionKind.DELIVER] if completed else [TransitionKind.COLLECT]
    ):
        inventory.execute(
            Transition(
                operation_id=f"test-{kind.value}",
                at=service.scenario.metadata.as_of,
                kind=kind,
                batch_id=booking.batch_id,
            )
        )
    before = inventory.delivery(booking.allocation.id)
    event = VolunteerUnavailable(
        **envelope(service, "carrying-unavailable", route.route.volunteer_id),
        payload="unavailable",
    )
    result = service.process(event)
    assert booking.batch_id in result.preserved_commitments
    assert inventory.delivery(booking.allocation.id) == before
    assert route in service.snapshot()[1].routes
    if not completed:
        assert result.status is PlanningStatus.RECOVERY_REQUIRED
        assert result.recovery[0].allocation_ids == (booking.allocation.id,)
        assert not result.released
    else:
        assert not result.recovery
    assert_conservation(service)


def test_donation_gap_replay_and_duplicate_conflict(service):
    stock = service.scenario.inventory[0]
    payload = Donation(
        collection_center_id=stock.collection_center_id,
        resource_id=stock.resource_id,
        quantity=2,
    )
    later = DonationReceived(**envelope(service, "donation-two", "donor", 2), payload=payload)
    early = DonationReceived(**envelope(service, "donation-one", "donor", 1), payload=payload)
    assert service.process(later, mode=Mode.STATIC).status is PlanningStatus.DEFERRED
    service.process(early, mode=Mode.STATIC)
    result = service.process(later, mode=Mode.STATIC)
    assert result.status is not PlanningStatus.DEFERRED
    assert service.process(later) == result
    assert (
        InventoryService(service.repository)
        .stock(stock.collection_center_id, stock.resource_id)
        .received_quantity
        == stock.received_quantity + 4
    )
    with pytest.raises(DomainError, match="different payload"):
        service.process(
            later.model_copy(update={"payload": payload.model_copy(update={"quantity": 9})})
        )
    assert_conservation(service)


def test_demand_decrease_releases_eligible_commitment_and_ignores_delayed_event(service):
    route = seed_plan(service)
    booking = route.bookings[0]
    a = booking.allocation
    event = DemandChanged(
        **envelope(service, "decrease", a.demand_id, 4),
        payload=DemandChangedPayload(
            shelter_id=a.shelter_id,
            resource_id=a.resource_id,
            requested_quantity=0,
            outstanding_quantity=0,
        ),
    )
    result = service.process(event)
    assert result.new_version == 3, result
    assert booking.allocation in result.released
    inventory = InventoryService(service.repository)
    assert inventory.demand(a.demand_id).requested_quantity == 0
    stale = event.model_copy(update={"event_id": "delayed-quantity", "aggregate_version": 3})
    assert service.process(stale).status is PlanningStatus.IGNORED
    assert service.snapshot()[1].version == 3
    assert_conservation(service)


def test_new_request_and_urgency_sequence(service):
    row = service.scenario.demands[0]
    demand = row.request.model_copy(update={"id": "request-new", "requested_quantity": 1})
    opened = RequestOpened(
        **envelope(service, "new-request", demand.id),
        payload=PrioritizedDemand(
            request=demand, urgency=Urgency.CRITICAL, delivery_deadline=row.delivery_deadline
        ),
    )
    result = service.process(opened)
    assert result.reserved and result.reserved[0].demand_id == demand.id, result
    assert (
        service.process(
            UrgencyChanged(
                **envelope(service, "new-priority", demand.id, 2),
                payload=Urgency.HIGH,
            )
        ).new_version
        == result.new_version
    )
    assert service.snapshot()[0].urgency[demand.id] is Urgency.HIGH
    assert_conservation(service)


def test_road_closure_never_publishes_closed_leg(service):
    prior = seed_plan(service).route
    origin, destination = next(
        (a.site_id, b.site_id)
        for a, b in zip(prior.stops, prior.stops[1:], strict=False)
        if a.site_id != b.site_id
    )
    result = service.process(
        TravelChanged(
            **envelope(service, "road-closed", "road"),
            payload=TravelLeg(origin=origin, destination=destination, closed=True),
        )
    )
    head, plan = service.snapshot()
    assert prior.vehicle_id in result.affected_vehicles
    assert head.legs[f"{origin}/{destination}"].closed
    for booked in plan.routes:
        if booked.route.vehicle_id not in head.disabled_vehicles:
            assert all(
                (a.site_id, b.site_id) != (origin, destination)
                for a, b in zip(booked.route.stops, booked.route.stops[1:], strict=False)
            )
    assert_conservation(service)


def test_unaffected_reserved_route_keeps_its_commitments(service):
    first = seed_plan(service)
    second_demand = service.scenario.demands[2].request
    second = service.process(
        UrgencyChanged(
            **envelope(service, "second-route", second_demand.id),
            payload=Urgency.CRITICAL,
        )
    )
    assert second.new_version == 3, second
    prior = service.snapshot()[1]
    unaffected = next(route for route in prior.routes if route != first)
    result = service.process(
        VolunteerUnavailable(
            **envelope(service, "one-crew-down", first.route.volunteer_id),
            payload="unavailable",
        )
    )
    assert result.new_version == 4, result
    assert unaffected in service.snapshot()[1].routes
    assert {booking.batch_id for booking in unaffected.bookings} <= set(
        result.preserved_commitments
    )
    assert_conservation(service)


@pytest.mark.parametrize("kind", [TransitionKind.CANCEL, TransitionKind.EXPIRE])
def test_reservation_release_events_are_idempotent(service, kind):
    booking = seed_plan(service).bookings[0]
    inventory = InventoryService(service.repository)
    batch = inventory.batch(booking.batch_id)
    event = ReservationReleased(
        **envelope(
            service,
            "release-notice",
            batch.id,
            at=batch.expires_at if kind is TransitionKind.EXPIRE else None,
        ),
        payload=kind,
    )
    result = service.process(event)
    assert inventory.batch(batch.id).status in {BatchStatus.CANCELLED, BatchStatus.EXPIRED}
    assert booking.allocation in result.released
    before = inventory.stock(
        booking.allocation.collection_center_id, booking.allocation.resource_id
    )
    assert service.process(event) == result
    assert (
        inventory.stock(booking.allocation.collection_center_id, booking.allocation.resource_id)
        == before
    )
    assert_conservation(service)


def test_concurrent_events_and_explicit_stale_plan(service):
    seed_plan(service)
    scenario = service.scenario
    events = [
        VolunteerUnavailable(
            **envelope(service, f"parallel-{i}", row.id),
            payload="unavailable",
        )
        for i, row in enumerate(scenario.volunteers[:2])
    ]
    barrier = Barrier(2)

    def process(event):
        barrier.wait(timeout=10)
        return service.process(event, mode=Mode.STATIC)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(process, events))
    assert set(service.snapshot()[0].unavailable) == {row.aggregate_id for row in events}
    delayed = events[0].model_copy(update={"event_id": "stale-publication"})
    with pytest.raises(StaleVersionError):
        service.process(delayed, expected_plan_version=1)
    assert len(service.audit()) == 3


class FaultOnce:
    def __init__(self, parent, *, ambiguous):
        self.parent = parent
        self.ambiguous = ambiguous
        self.triggered = False

    def __getattr__(self, key):
        return getattr(self.parent, key)

    def commit(self, actions):
        if not self.triggered and any(
            getattr(action, "record", None) is not None
            and action.record.key.startswith("replan-event#")
            for action in actions
        ):
            self.triggered = True
            if self.ambiguous:
                self.parent.commit(actions)
                raise AmbiguousWrite("reply lost after transaction")
            raise StorageError("injected rejection before commit")
        self.parent.commit(actions)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_atomic_failure_and_crash_replay(service, ambiguous):
    route = seed_plan(service)
    booking = route.bookings[0]
    event = VolunteerUnavailable(
        **envelope(service, "fault-event", route.route.volunteer_id),
        payload="unavailable",
    )
    fault = FaultOnce(service.repository, ambiguous=ambiguous)
    process = ReplanningService(
        fault, service.scenario, service.plan_id, routing_config=service.routing_config
    )
    previous = service.snapshot()
    if ambiguous:
        observed = process.process(event)
        assert observed == service.process(event)
    else:
        with pytest.raises(StorageError):
            process.process(event)
        assert service.snapshot() == previous
        assert (
            InventoryService(service.repository).batch(booking.batch_id).status
            is BatchStatus.RESERVED
        )
        observed = service.process(event)
    assert observed.new_version == previous[1].version + 1, observed
    assert len(service.audit()) == 2
    assert_conservation(service)


def test_timeout_retains_previous_plan_and_explicitly_disables_route(service):
    route = seed_plan(service)
    prior = service.snapshot()[1]
    limited = ReplanningService(
        service.repository,
        service.scenario,
        service.plan_id,
        allocation_config=SolverConfig(time_limit_seconds=0),
    )
    event = VolunteerUnavailable(
        **envelope(service, "timed-event", route.route.volunteer_id),
        payload="unavailable",
    )
    result = limited.process(event)
    head, plan = service.snapshot()
    assert result.status is PlanningStatus.DEGRADED
    assert result.allocation_status == "UNKNOWN"
    assert plan == prior
    assert route.route.vehicle_id in head.disabled_vehicles
    assert not result.released and not result.reserved
    assert_conservation(service)


def test_infeasible_routing_retains_prior(service):
    route = seed_plan(service)
    prior = service.snapshot()[1]
    required = ReplanningService(
        service.repository,
        service.scenario,
        service.plan_id,
        routing_config=RoutingConfig(shift_seconds=1, require_all=True),
    )
    event = VolunteerUnavailable(
        **envelope(service, "blocked-event", route.route.volunteer_id),
        payload="unavailable",
    )
    result = required.process(event)
    assert result.routing_status == "INFEASIBLE"
    assert result.status is PlanningStatus.DEGRADED
    assert service.snapshot()[1] == prior
    assert_conservation(service)


def test_independent_validator_rejects_duplicate_route(service):
    route = seed_plan(service)
    plan = service.snapshot()[1]
    with pytest.raises(DomainError, match="duplicates"):
        validate_replacement(
            plan.model_copy(update={"routes": (route, route)}),
            (),
            StagedRepository(service.repository),
            set(),
        )


def test_oversized_replan_keeps_frozen_custody_and_cannot_publish(service, monkeypatch):
    route = seed_plan(service)
    booking = route.bookings[0]
    inventory = InventoryService(service.repository)
    inventory.execute(
        Transition(
            operation_id="p14-protect",
            kind=TransitionKind.COLLECT,
            at=service.scenario.metadata.as_of,
            batch_id=booking.batch_id,
            expected_batch_version=1,
        )
    )
    previous = service.snapshot()[1]
    protected_before = inventory.batch(booking.batch_id)
    stock_before = verify_inventory(service.repository)
    monkeypatch.setattr("wintergrid.replanning.service.MAX_ACTIONS", 3)
    outcome = service.process(
        VolunteerUnavailable(
            **envelope(service, "p14-limit", route.route.volunteer_id), payload="unavailable"
        ),
        mode=Mode.FULL,
    )
    assert outcome.atomic_actions > 3
    assert outcome.status is PlanningStatus.RECOVERY_REQUIRED
    assert service.snapshot()[1] == previous
    assert inventory.batch(booking.batch_id) == protected_before
    assert verify_inventory(service.repository) == stock_before
    assert outcome == service.event_result(
        VolunteerUnavailable(
            **envelope(service, "p14-limit", route.route.volunteer_id), payload="unavailable"
        )
    )
