import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from wintergrid.domain.common import DomainError, StaleVersionError
from wintergrid.domain.delivery import DeliveryStatus
from wintergrid.domain.inventory import Inventory, ReservationStatus
from wintergrid.domain.resources import Allocation, ResourceDemand, ResourceType
from wintergrid.inventory.models import (
    BatchStatus,
    Receive,
    ReservationLine,
    Reserve,
    Transition,
    TransitionKind,
)
from wintergrid.inventory.repository import (
    AmbiguousWrite,
    InMemoryRepository,
    Record,
    RetryableStorageError,
    TransactionLimitError,
    Write,
    WriteConflict,
)
from wintergrid.inventory.service import (
    InventoryService,
    OperationConflict,
    OutcomeUnknown,
    RetryPolicy,
)
from wintergrid.inventory.settings import DynamoSettings

NOW = datetime(2026, 12, 17, 6, tzinfo=UTC)
DUE = NOW + timedelta(minutes=2)
RESOURCES = ("blanket", "kit")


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
        pytest.skip("set WINTERGRID_RUN_DYNAMODB_TESTS=1 for real DynamoDB Local tests")
    from wintergrid.inventory.dynamo import DynamoRepository

    settings = DynamoSettings.from_env()
    if settings.mode != "local":
        pytest.fail("integration tests require DynamoDB Local")
    settings = replace(settings, table=f"wintergrid-p5-test-{uuid4().hex}")
    repo = DynamoRepository(settings)
    repo.initialize_local_table()
    try:
        yield repo
    finally:
        repo.client.delete_table(TableName=settings.table)


@pytest.fixture
def service(repository):
    inventory = InventoryService(repository)
    inventory.initialize(
        resources=tuple(
            ResourceType(
                id=resource, name=resource, unit="item", grams_per_unit=500, created_at=NOW
            )
            for resource in RESOURCES
        ),
        inventories=tuple(
            Inventory(
                id=f"stock-{resource}",
                collection_center_id="center",
                resource_id=resource,
                received_quantity=quantity,
                created_at=NOW,
                updated_at=NOW,
            )
            for resource, quantity in zip(RESOURCES, (8, 4), strict=True)
        ),
        demands=tuple(
            ResourceDemand(
                id=f"demand-{resource}",
                shelter_id="shelter",
                resource_id=resource,
                requested_quantity=150,
                created_at=NOW,
                updated_at=NOW,
            )
            for resource in RESOURCES
        ),
    )
    return inventory


def reserve(name, *, amounts=(2, 1), expected=None, at=NOW):
    return Reserve(
        operation_id=f"reserve-{name}",
        batch_id=f"batch-{name}",
        at=at,
        expires_at=DUE,
        lines=tuple(
            ReservationLine(
                allocation=Allocation(
                    id=f"{name}-{resource}",
                    demand_id=f"demand-{resource}",
                    shelter_id="shelter",
                    collection_center_id="center",
                    resource_id=resource,
                    quantity=quantity,
                    created_at=NOW,
                ),
                expected_inventory_version=expected,
            )
            for resource, quantity in zip(RESOURCES, amounts, strict=True)
        ),
    )


def transition(name, kind, *, at=NOW, operation_id=None, expected=None):
    return Transition(
        operation_id=operation_id or f"{kind}-{name}",
        kind=kind,
        batch_id=f"batch-{name}",
        expected_batch_version=expected,
        at=at,
    )


def assert_balance(service, resource, values):
    stock = service.stock("center", resource)
    observed = stock.balance
    assert (
        observed.available,
        observed.reserved,
        observed.in_transit,
        observed.delivered,
    ) == values
    assert sum(values) == stock.received_quantity


def race(service, *commands):
    barrier = Barrier(len(commands))

    def submit(command):
        worker_service = InventoryService(service.repository)
        barrier.wait(timeout=10)
        try:
            return worker_service.execute(command)
        except DomainError as error:
            return error

    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        return list(pool.map(submit, commands))


def test_complete_lifecycle_receipt_audit_and_immutability(service):
    receive = Receive(
        operation_id="receive-blankets",
        collection_center_id="center",
        resource_id="blanket",
        quantity=2,
        expected_inventory_version=1,
        at=NOW,
    )
    original = service.execute(receive)
    service.execute(reserve("lifecycle"))
    assert_balance(service, "blanket", (8, 2, 0, 0))
    assert_balance(service, "kit", (3, 1, 0, 0))
    assert service.demand("demand-blanket").outstanding_quantity == 148
    collected = service.execute(transition("lifecycle", TransitionKind.COLLECT, expected=1))
    assert collected.batch_status is BatchStatus.IN_TRANSIT
    assert_balance(service, "blanket", (8, 0, 2, 0))
    assert_balance(service, "kit", (3, 0, 1, 0))
    delivered = transition("lifecycle", TransitionKind.DELIVER, at=NOW + timedelta(minutes=1))
    receipt = service.execute(delivered)
    assert receipt.batch_status is BatchStatus.DELIVERED
    assert_balance(service, "blanket", (8, 0, 0, 2))
    assert_balance(service, "kit", (3, 0, 0, 1))
    assert service.stock("center", "kit").reservations[0].status is ReservationStatus.DELIVERED
    completed = service.delivery("lifecycle-kit")
    assert completed.status is DeliveryStatus.COMPLETED
    assert completed.completed_at == delivered.at
    assert service.execute(delivered) == receipt
    assert service.execute(receive) == original
    with pytest.raises(DomainError, match="invalid reservation transition"):
        service.execute(transition("lifecycle", TransitionKind.CANCEL))
    with pytest.raises(DomainError, match="invalid reservation transition"):
        service.execute(delivered.model_copy(update={"operation_id": "deliver-lifecycle-again"}))
    assert service.delivery("lifecycle-kit") == completed
    assert len(service.audit()) == 7
    for row in service.audit():
        assert sum(row.before.model_dump().values()) == row.received_before
        assert sum(row.after.model_dump().values()) == row.received_after


def test_insufficient_second_resource_rolls_back_entire_reservation(service, repository):
    failed = reserve("failed", amounts=(2, 5))
    with pytest.raises(DomainError, match="insufficient available inventory"):
        service.execute(failed)
    assert_balance(service, "blanket", (8, 0, 0, 0))
    assert_balance(service, "kit", (4, 0, 0, 0))
    assert service.demand("demand-blanket").allocations == ()
    assert not list(repository.scan("batch#"))
    assert not list(repository.scan("delivery#"))
    assert service.audit() == ()
    with pytest.raises(OperationConflict):
        service.execute(failed.model_copy(update={"lines": failed.lines[:1]}))
    service.execute(
        Receive(
            operation_id="replenish-kit",
            collection_center_id="center",
            resource_id="kit",
            quantity=1,
            at=NOW,
        )
    )
    assert service.execute(failed).batch_status is BatchStatus.RESERVED


def test_repository_real_conditional_rollback(repository):
    first = Record("test#first", 1, "{}")
    second = Record("test#second", 1, "{}")
    repository.commit((Write(first, None), Write(second, None)))
    with pytest.raises(WriteConflict):
        repository.commit(
            (
                Write(Record(first.key, 2, '{"changed":true}'), 1),
                Write(Record(second.key, 3, '{"changed":true}'), 2),
            )
        )
    assert repository.read((first.key, second.key)) == {first.key: first, second.key: second}


def test_concurrent_duplicates_and_conflicting_operation_payloads(service):
    original = reserve("duplicate")
    left, right = race(service, original, original)
    assert left == right
    assert left.batch_status is BatchStatus.RESERVED
    assert_balance(service, "kit", (3, 1, 0, 0))
    assert len(service.audit(original.operation_id)) == 2
    with pytest.raises(OperationConflict):
        service.execute(original.model_copy(update={"batch_id": "another-batch"}))
    with pytest.raises(DomainError, match="already has a reservation"):
        service.execute(
            original.model_copy(
                update={
                    "operation_id": "second-claim",
                    "batch_id": "another-batch",
                }
            )
        )


def test_concurrent_competing_reservations_and_cancellations(service):
    commands = (reserve("compete-a", amounts=(5, 3)), reserve("compete-b", amounts=(5, 3)))
    outputs = race(service, *commands)
    accepted = [result for result in outputs if not isinstance(result, Exception)]
    assert len(accepted) == 1
    assert_balance(service, "blanket", (3, 5, 0, 0))
    assert_balance(service, "kit", (1, 3, 0, 0))
    name = accepted[0].batch_id.removeprefix("batch-")
    first = transition(name, TransitionKind.CANCEL, operation_id="cancellation-a")
    second = transition(name, TransitionKind.CANCEL, operation_id="cancellation-b")
    outcomes = race(service, first, second)
    winner = next(result for result in outcomes if not isinstance(result, Exception))
    assert sum(isinstance(result, DomainError) for result in outcomes) == 1
    assert service.execute(first if winner.operation_id == first.operation_id else second) == winner
    assert_balance(service, "blanket", (8, 0, 0, 0))
    assert_balance(service, "kit", (4, 0, 0, 0))
    assert service.demand("demand-kit").outstanding_quantity == 150
    assert len(service.audit()) == 4


def test_expiration_worker_and_collection_race(service):
    service.execute(reserve("race"))
    collect = transition("race", TransitionKind.COLLECT, at=DUE - timedelta(seconds=1))
    expire = transition("race", TransitionKind.EXPIRE, at=DUE)
    outcomes = race(service, collect, expire)
    successes = [item for item in outcomes if not isinstance(item, Exception)]
    assert len(successes) == 1
    assert service.expire(DUE).expired == ()
    if successes[0].batch_status is BatchStatus.IN_TRANSIT:
        assert_balance(service, "blanket", (6, 0, 2, 0))
    else:
        assert service.batch("batch-race").status is BatchStatus.EXPIRED
        assert_balance(service, "blanket", (8, 0, 0, 0))
    assert len(service.audit()) == 4


def test_expiration_boundaries_and_no_second_release(service):
    service.execute(reserve("expires"))
    with pytest.raises(DomainError, match="not due"):
        service.execute(transition("expires", TransitionKind.EXPIRE, at=NOW))
    with pytest.raises(DomainError, match="has expired"):
        service.execute(transition("expires", TransitionKind.COLLECT, at=DUE))
    assert service.expire(DUE - timedelta(microseconds=1)).expired == ()
    assert service.expire(DUE).expired == ("batch-expires",)
    assert service.expire(DUE + timedelta(hours=1)).expired == ()
    assert service.batch("batch-expires").status is BatchStatus.EXPIRED
    assert service.delivery("expires-kit").status is DeliveryStatus.CANCELLED
    assert_balance(service, "kit", (4, 0, 0, 0))
    assert len(service.audit()) == 4


def test_explicit_stale_versions_are_rejected(service):
    service.execute(reserve("first", expected=1))
    with pytest.raises(StaleVersionError):
        service.execute(reserve("stale", expected=1))
    with pytest.raises(StaleVersionError):
        service.execute(transition("first", TransitionKind.COLLECT, expected=2))
    assert_balance(service, "blanket", (6, 2, 0, 0))
    assert len(service.audit()) == 2


def test_multiple_lines_on_same_inventory_are_coalesced(service):
    first = reserve("a").lines[0]
    second = reserve("b").lines[0]
    command = reserve("combined").model_copy(update={"lines": (first, second)})
    service.execute(command)
    stock = service.stock("center", "blanket")
    assert stock.version == 3
    assert_balance(service, "blanket", (4, 4, 0, 0))
    assert len(service.audit(command.operation_id)) == 1
    service.execute(transition("combined", TransitionKind.CANCEL))
    assert_balance(service, "blanket", (8, 0, 0, 0))
    assert stock.version + 2 == service.stock("center", "blanket").version


class AmbiguousRepository:
    """Inject a lost reply after a genuine underlying transaction succeeds."""

    def __init__(self, inner, *, block_reconciliation=False):
        self.inner = inner
        self.lost = False
        self.block_reconciliation = block_reconciliation

    def get(self, key):
        if self.lost and self.block_reconciliation:
            raise RetryableStorageError("injected read timeout")
        return self.inner.get(key)

    def read(self, keys):
        return self.inner.read(keys)

    def scan(self, prefix):
        return self.inner.scan(prefix)

    def commit(self, writes):
        self.inner.commit(writes)
        if not self.lost and any(write.record.key.startswith("batch#") for write in writes):
            self.lost = True
            raise AmbiguousWrite("injected lost reply after commit")


def test_ambiguous_write_is_reconciled_exactly_once(service, repository):
    wrapper = AmbiguousRepository(repository)
    recovering = InventoryService(wrapper, RetryPolicy(initial_delay=0))
    command = reserve("ambiguous")
    receipt = recovering.execute(command)
    assert wrapper.lost
    assert receipt == InventoryService(repository).execute(command)
    assert len(service.audit(command.operation_id)) == 2
    assert_balance(service, "blanket", (6, 2, 0, 0))


def test_unreconciled_outcome_can_be_replayed_later(service, repository):
    wrapper = AmbiguousRepository(repository, block_reconciliation=True)
    recovering = InventoryService(wrapper, RetryPolicy(attempts=1))
    command = reserve("wire-timeout")
    with pytest.raises(OutcomeUnknown, match="original operation ID"):
        recovering.execute(command)
    receipt = InventoryService(repository).execute(command)
    assert receipt.batch_status is BatchStatus.RESERVED
    assert_balance(service, "blanket", (6, 2, 0, 0))
    assert len(service.audit(command.operation_id)) == 2


def test_atomic_size_limit_is_not_split(service, repository):
    lines = tuple(reserve(f"oversize-{i}").lines[0] for i in range(100))
    command = reserve("oversize").model_copy(update={"lines": lines})
    with pytest.raises(TransactionLimitError, match="atomic write limit"):
        service.execute(command)
    assert not list(repository.scan("batch#"))
    assert not list(repository.scan("delivery#"))
    assert service.audit() == ()
    assert_balance(service, "blanket", (8, 0, 0, 0))


def test_database_modes_restrict_local_endpoint():
    with pytest.raises(ValueError, match="loopback"):
        DynamoSettings(endpoint="http://example.com:8000")
    with pytest.raises(ValueError, match="cloud configuration"):
        DynamoSettings(mode="cloud")
    assert DynamoSettings(mode="cloud", endpoint=None).endpoint is None


@pytest.mark.dynamodb_local
@pytest.mark.parametrize("repository", ["local"], indirect=True)
def test_independent_inventory_clients_reconcile_contention(repository):
    from wintergrid.inventory.multiprocess import run_multiprocess

    result = run_multiprocess(repository, requests=12, stock=5, processes=3)
    assert len(result["process_ids"]) == 3
    assert result["threads_used"] == 12
    assert result["accepted"] == 5
    assert result["negative_stock"] == result["duplicate_reservations"] == 0
    assert result["partial_failed_transactions"] == 0
    assert result["inventory_conservation_percent"] == 100
