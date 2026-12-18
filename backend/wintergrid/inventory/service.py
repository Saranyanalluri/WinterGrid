"""Atomic inventory application service using P1 lifecycle methods."""

import json
from collections.abc import Callable
from contextlib import ExitStack
from hashlib import sha256
from random import uniform
from threading import Lock
from time import perf_counter, sleep
from typing import Annotated, TypeVar

from pydantic import Field, TypeAdapter

from wintergrid.domain.common import DomainError, Snapshot, StaleVersionError, UtcTimestamp
from wintergrid.domain.delivery import Delivery, DeliveryStatus, transition_delivery
from wintergrid.domain.inventory import Inventory, release_cancelled_allocation
from wintergrid.domain.resources import Allocation, ResourceDemand, ResourceType

from .models import (
    AuditEntry,
    BatchStatus,
    ExpirationResult,
    Operation,
    Receipt,
    Receive,
    ReservationBatch,
    Reserve,
    Revision,
    Transition,
    TransitionKind,
)
from .repository import (
    MAX_ACTIONS,
    AmbiguousWrite,
    Record,
    Repository,
    RetryableStorageError,
    StorageError,
    TransactionLimitError,
    Write,
    WriteConflict,
    check_writes,
)

Mutation = Reserve | Transition | Receive
T = TypeVar("T", bound=Snapshot)


class OperationConflict(DomainError):
    """An operation ID is already bound to a different command."""


class InsufficientInventory(DomainError):
    """The reservation would exceed available inventory."""


class InsufficientDemand(DomainError):
    """The reservation would exceed outstanding demand."""


class RetryExhausted(StorageError):
    """The command could not acquire a consistent write within its retry budget."""


class OutcomeUnknown(StorageError):
    """A possibly committed operation could not be reconciled."""


class RetryPolicy(Snapshot):
    attempts: Annotated[int, Field(strict=True, ge=1, le=50)] = 32
    initial_delay: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 0.003
    max_delay: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 0.08


def _stock_key(center: str, resource: str) -> str:
    return f"stock#{center}#{resource}"


def _stock_for(allocation: Allocation) -> str:
    return _stock_key(allocation.collection_center_id, allocation.resource_id)


def _id(prefix: str, value: str) -> str:
    return f"{prefix}-" + sha256(value.encode()).hexdigest()[:40]


def _record(key: str, model: Snapshot, version: int) -> Record:
    return Record(key, version, model.model_dump_json())


def _fingerprint(command: Mutation) -> str:
    text = json.dumps(command.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return sha256(text.encode()).hexdigest()


class _Changes:
    def __init__(self, original: dict[str, Record]) -> None:
        self.original = original
        self.changed: dict[str, Record] = {}

    def get(self, key: str, model: type[T], *, original: bool = False) -> T:
        row = self.changed.get(key) if not original else None
        row = row or self.original.get(key)
        if row is None:
            raise DomainError(f"missing inventory data: {key}")
        return model.model_validate_json(row.payload)

    def put(self, row: Record) -> None:
        self.changed[row.key] = row

    def writes(self) -> tuple[Write, ...]:
        return tuple(
            Write(row, self.original[key].version if key in self.original else None)
            for key, row in sorted(self.changed.items())
        )


class InventoryService:
    def __init__(self, repository: Repository, retry: RetryPolicy | None = None) -> None:
        self.repository = repository
        self.retry = retry or RetryPolicy()
        self._reservation_locks = tuple(Lock() for _ in range(128))

    def initialize(
        self,
        *,
        resources: tuple[ResourceType, ...],
        inventories: tuple[Inventory, ...],
        demands: tuple[ResourceDemand, ...],
    ) -> None:
        """Seed fresh ledgers and requests in one conditional transaction."""
        self.repository.commit(
            self.initial_records(resources=resources, inventories=inventories, demands=demands)
        )

    @staticmethod
    def initial_records(
        *,
        resources: tuple[ResourceType, ...],
        inventories: tuple[Inventory, ...],
        demands: tuple[ResourceDemand, ...],
    ) -> tuple[Write, ...]:
        """Prepare creates for an empty inventory namespace."""
        ids = {resource.id for resource in resources}
        if any(stock.reservations or stock.resource_id not in ids for stock in inventories):
            raise DomainError("seed stock must use a supplied resource and have no reservations")
        if any(
            row.allocations or row.released_allocation_ids or row.resource_id not in ids
            for row in demands
        ):
            raise DomainError("seed demand must use a supplied resource and have no commitments")
        rows = [_record(f"resource#{item.id}", item, 1) for item in resources]
        rows.extend(
            _record(_stock_key(item.collection_center_id, item.resource_id), item, item.version)
            for item in inventories
        )
        rows.extend(_record(f"demand#{item.id}", item, item.version) for item in demands)
        return tuple(Write(row, None) for row in rows)

    def stock(self, center: str, resource: str) -> Inventory:
        return self._get(_stock_key(center, resource), Inventory)

    def demand(self, demand_id: str) -> ResourceDemand:
        return self._get(f"demand#{demand_id}", ResourceDemand)

    def batch(self, batch_id: str) -> ReservationBatch:
        return self._get(f"batch#{batch_id}", ReservationBatch)

    def delivery(self, allocation_id: str) -> Delivery:
        return self._get(f"delivery#{allocation_id}", Delivery)

    def audit(self, operation_id: str | None = None) -> tuple[AuditEntry, ...]:
        prefix = f"audit#{operation_id}#" if operation_id else "audit#"
        return tuple(
            AuditEntry.model_validate_json(record.payload)
            for record in sorted(self.repository.scan(prefix), key=lambda record: record.key)
        )

    def _get(self, key: str, model: type[T]) -> T:
        record = self.repository.get(key)
        if record is None:
            raise DomainError(f"missing inventory data: {key}")
        return model.model_validate_json(record.payload)

    def _operation(self, key: str, fingerprint: str) -> tuple[Record | None, Receipt | None]:
        row = self.repository.get(key)
        if row is None:
            return None, None
        operation = Operation.model_validate_json(row.payload)
        if operation.fingerprint != fingerprint:
            raise OperationConflict("operation ID already has a different payload")
        return row, operation.receipt

    def execute(
        self,
        command: Mutation,
        *,
        observe_retry: Callable[[str, float | None, float], None] | None = None,
    ) -> Receipt:
        command = type(command).model_validate(command)
        fingerprint = _fingerprint(command)
        key = f"op#{command.operation_id}"
        unresolved = False
        last: Exception | None = None
        for attempt in range(self.retry.attempts):
            try:
                row, replay = self._operation(key, fingerprint)
                if replay is not None:
                    return replay
                if row is None:
                    row = _record(key, Operation(fingerprint=fingerprint), 1)
                    self.repository.commit((Write(row, None),))
                try:
                    if isinstance(command, Reserve):
                        return self._reserve_with_admission(command, row, fingerprint)
                    return self._apply(command, row, fingerprint)
                except DomainError:
                    # A concurrent copy may have committed while this copy was reading.
                    _, replay = self._operation(key, fingerprint)
                    if replay is not None:
                        return replay
                    raise
            except (WriteConflict, RetryableStorageError) as error:
                unresolved |= isinstance(error, AmbiguousWrite)
                last = error
                delay = None
                slept = 0.0
                if attempt + 1 < self.retry.attempts:
                    delay = uniform(
                        0, min(self.retry.max_delay, self.retry.initial_delay * (2**attempt))
                    )
                    started = perf_counter()
                    sleep(delay)
                    slept = perf_counter() - started
                if observe_retry is not None:
                    observe_retry(type(error).__name__, delay, slept)
        try:
            _, replay = self._operation(key, fingerprint)
            if replay is not None:
                return replay
        except RetryableStorageError as error:
            last = error
            unresolved = True
        if unresolved:
            raise OutcomeUnknown(
                "retry this exact command with its original operation ID"
            ) from last
        raise RetryExhausted("operation contention exceeded the retry budget") from last

    def _reserve_with_admission(
        self, command: Reserve, operation: Record, fingerprint: str
    ) -> Receipt:
        # Avoid racing our own read/conditional-write cycles. The transaction still
        # checks versions against mutations and reservations from other instances.
        keys = {
            key
            for line in command.lines
            for key in (_stock_for(line.allocation), f"demand#{line.allocation.demand_id}")
        }
        stripes = sorted({hash(key) % len(self._reservation_locks) for key in keys})
        with ExitStack() as locks:
            for index in stripes:
                locks.enter_context(self._reservation_locks[index])
            return self._apply(command, operation, fingerprint)

    def _read(self, keys: set[str], operation: Record) -> _Changes:
        rows = self.repository.read(tuple(sorted(keys)))
        return _Changes({**rows, operation.key: operation})

    def _apply(self, command: Mutation, operation: Record, fingerprint: str) -> Receipt:
        batch = None
        if isinstance(command, Reserve):
            changes, batch = self._reserve(command, operation)
        elif isinstance(command, Transition):
            changes, batch = self._transition(command, operation)
        else:
            changes = self._receive(command, operation)
        stock_rows = [row for row in changes.changed.values() if row.key.startswith("stock#")]
        for row in stock_rows:
            previous = changes.get(row.key, Inventory, original=True)
            current = changes.get(row.key, Inventory)
            audit = AuditEntry(
                operation_id=command.operation_id,
                kind=command.kind,
                inventory_id=current.id,
                collection_center_id=current.collection_center_id,
                resource_id=current.resource_id,
                batch_id=batch.id if batch else None,
                at=command.at,
                recorded_at=current.updated_at,
                previous_version=previous.version,
                version=current.version,
                received_before=previous.received_quantity,
                received_after=current.received_quantity,
                before=previous.balance,
                after=current.balance,
            )
            changes.put(_record(f"audit#{command.operation_id}#{row.key}", audit, 1))
        receipt = Receipt(
            operation_id=command.operation_id,
            kind=command.kind,
            batch_id=batch.id if batch else None,
            batch_status=batch.status if batch else None,
            revisions=tuple(
                Revision(key=key, version=row.version)
                for key, row in sorted(changes.changed.items())
            ),
        )
        changes.put(_record(operation.key, Operation(fingerprint=fingerprint, receipt=receipt), 2))
        writes = changes.writes()
        check_writes(writes)
        self.repository.commit(writes)
        return receipt

    def _reserve(self, command: Reserve, operation: Record) -> tuple[_Changes, ReservationBatch]:
        allocations = tuple(line.allocation for line in command.lines)
        stock_keys = {_stock_for(allocation) for allocation in allocations}
        demand_keys = {f"demand#{allocation.demand_id}" for allocation in allocations}
        batch_key = f"batch#{command.batch_id}"
        delivery_keys = {f"delivery#{allocation.id}" for allocation in allocations}
        resource_keys = {f"resource#{allocation.resource_id}" for allocation in allocations}
        if 2 + 2 * len(stock_keys) + len(demand_keys) + len(delivery_keys) > MAX_ACTIONS:
            raise TransactionLimitError("reservation would exceed the atomic write limit")
        changes = self._read(
            {batch_key, *stock_keys, *demand_keys, *delivery_keys, *resource_keys}, operation
        )
        if batch_key in changes.original:
            raise DomainError("reservation batch ID already exists")
        if any(key in changes.original for key in delivery_keys):
            raise DomainError("allocation already has a reservation")
        applied_at = max(
            command.at,
            *(changes.get(key, Inventory).updated_at for key in stock_keys),
            *(changes.get(key, ResourceDemand).updated_at for key in demand_keys),
        )
        if command.expires_at <= applied_at:
            raise DomainError("reservation expiration must follow the effective stock snapshot")
        for line in command.lines:
            allocation = line.allocation
            if allocation.created_at > command.at:
                raise DomainError("allocation was created after the reservation command")
            stock_key = _stock_for(allocation)
            demand_key = f"demand#{allocation.demand_id}"
            if line.expected_inventory_version is not None:
                changes.get(stock_key, Inventory, original=True).require_version(
                    line.expected_inventory_version
                )
            if line.expected_demand_version is not None:
                changes.get(demand_key, ResourceDemand, original=True).require_version(
                    line.expected_demand_version
                )
            stock = changes.get(stock_key, Inventory)
            demand = changes.get(demand_key, ResourceDemand)
            if allocation not in demand.allocations:
                if allocation.quantity > demand.outstanding_quantity:
                    raise InsufficientDemand("insufficient outstanding demand")
                demand = demand.allocate(allocation, expected_version=demand.version, at=applied_at)
                changes.put(_record(demand_key, demand, demand.version))
            if allocation.quantity > stock.balance.available:
                raise InsufficientInventory("insufficient available inventory")
            reservation_id = _id("reservation", allocation.id)
            stock = stock.reserve(
                reservation_id,
                demand,
                allocation.id,
                expected_version=stock.version,
                expected_demand_version=demand.version,
                at=applied_at,
            )
            changes.put(_record(stock_key, stock, stock.version))
            delivery = Delivery(
                id=_id("delivery", allocation.id),
                reservation_id=reservation_id,
                allocation=allocation,
                resource=changes.get(f"resource#{allocation.resource_id}", ResourceType),
                created_at=applied_at,
                updated_at=applied_at,
            )
            changes.put(_record(f"delivery#{allocation.id}", delivery, delivery.version))

        batch = ReservationBatch(
            id=command.batch_id,
            allocations=allocations,
            expires_at=command.expires_at,
            created_at=applied_at,
            updated_at=applied_at,
        )
        changes.put(_record(batch_key, batch, batch.version))
        return changes, batch

    def _transition(
        self, command: Transition, operation: Record
    ) -> tuple[_Changes, ReservationBatch]:
        existing = self.batch(command.batch_id)
        batch_key = f"batch#{command.batch_id}"
        stock_keys = {_stock_for(allocation) for allocation in existing.allocations}
        delivery_keys = {f"delivery#{allocation.id}" for allocation in existing.allocations}
        release = command.kind in {TransitionKind.CANCEL, TransitionKind.EXPIRE}
        demand_keys = (
            {f"demand#{allocation.demand_id}" for allocation in existing.allocations}
            if release
            else set()
        )
        changes = self._read({batch_key, *stock_keys, *delivery_keys, *demand_keys}, operation)
        batch = changes.get(batch_key, ReservationBatch)
        if command.expected_batch_version is not None:
            batch.require_version(command.expected_batch_version)
        next_batch, next_delivery = _transition_status(batch, command)
        applied_at = max(
            command.at,
            batch.updated_at,
            *(changes.get(key, Inventory).updated_at for key in stock_keys),
            *(changes.get(key, Delivery).updated_at for key in delivery_keys),
            *(changes.get(key, ResourceDemand).updated_at for key in demand_keys),
        )
        for allocation in batch.allocations:
            stock_key = _stock_for(allocation)
            delivery_key = f"delivery#{allocation.id}"
            stock = changes.get(stock_key, Inventory)
            delivery = changes.get(delivery_key, Delivery)
            if delivery.allocation != allocation:
                raise DomainError("reservation batch and delivery allocation disagree")
            delivery, stock = transition_delivery(
                delivery,
                stock,
                next_delivery,
                expected_delivery_version=delivery.version,
                expected_inventory_version=stock.version,
                expected_reservation_version=stock.reservation(delivery.reservation_id).version,
                at=applied_at,
            )
            changes.put(_record(delivery_key, delivery, delivery.version))
            changes.put(_record(stock_key, stock, stock.version))
            if release:
                demand_key = f"demand#{allocation.demand_id}"
                demand = changes.get(demand_key, ResourceDemand)
                reopened = release_cancelled_allocation(
                    demand,
                    stock,
                    delivery.reservation_id,
                    expected_demand_version=demand.version,
                    expected_inventory_version=stock.version,
                    at=applied_at,
                )
                changes.put(_record(demand_key, reopened, reopened.version))

        batch = ReservationBatch.model_validate(
            {
                **batch.model_dump(),
                "status": next_batch,
                "version": batch.version + 1,
                "updated_at": applied_at,
            }
        )
        changes.put(_record(batch_key, batch, batch.version))
        return changes, batch

    def _receive(self, command: Receive, operation: Record) -> _Changes:
        stock_key = _stock_key(command.collection_center_id, command.resource_id)
        changes = self._read({stock_key}, operation)
        stock = changes.get(stock_key, Inventory)
        expected = command.expected_inventory_version or stock.version
        stock = stock.receive(
            command.quantity, expected_version=expected, at=max(command.at, stock.updated_at)
        )
        changes.put(_record(stock_key, stock, stock.version))
        return changes

    def expire(self, now: UtcTimestamp, *, limit: int = 100) -> ExpirationResult:
        """Process due batches explicitly, never through TTL infrastructure."""
        if limit < 1:
            raise ValueError("expiration limit must be positive")
        now = TypeAdapter(UtcTimestamp).validate_python(now)
        candidates = (
            ReservationBatch.model_validate_json(row.payload)
            for row in self.repository.scan("batch#")
        )
        due = sorted(
            (
                item
                for item in candidates
                if item.status is BatchStatus.RESERVED and item.expires_at <= now
            ),
            key=lambda item: (item.expires_at, item.id),
        )[:limit]
        expired, skipped, pending = [], [], []
        for batch in due:
            try:
                self.execute(
                    Transition(
                        operation_id=_id("expire", f"{batch.id}/{batch.version}"),
                        kind=TransitionKind.EXPIRE,
                        batch_id=batch.id,
                        expected_batch_version=batch.version,
                        at=batch.expires_at,
                    )
                )
            except StaleVersionError:
                skipped.append(batch.id)
            except (RetryExhausted, OutcomeUnknown):
                pending.append(batch.id)
            else:
                expired.append(batch.id)
        return ExpirationResult(
            expired=tuple(expired), skipped=tuple(skipped), pending=tuple(pending)
        )


_TRANSITIONS = {
    TransitionKind.CANCEL: (BatchStatus.RESERVED, BatchStatus.CANCELLED, DeliveryStatus.CANCELLED),
    TransitionKind.EXPIRE: (BatchStatus.RESERVED, BatchStatus.EXPIRED, DeliveryStatus.CANCELLED),
    TransitionKind.COLLECT: (
        BatchStatus.RESERVED,
        BatchStatus.IN_TRANSIT,
        DeliveryStatus.IN_TRANSIT,
    ),
    TransitionKind.DELIVER: (
        BatchStatus.IN_TRANSIT,
        BatchStatus.DELIVERED,
        DeliveryStatus.COMPLETED,
    ),
}


def _transition_status(
    batch: ReservationBatch, command: Transition
) -> tuple[BatchStatus, DeliveryStatus]:
    before, after, delivery = _TRANSITIONS[command.kind]
    if batch.status is not before:
        raise DomainError(f"invalid reservation transition from {batch.status} via {command.kind}")
    if command.at < batch.created_at:
        raise DomainError("command predates the reservation batch")
    if command.kind is TransitionKind.EXPIRE and command.at < batch.expires_at:
        raise DomainError("reservation is not due for expiration")
    if command.kind is TransitionKind.COLLECT and command.at >= batch.expires_at:
        raise DomainError("reservation has expired and cannot be collected")
    return after, delivery
