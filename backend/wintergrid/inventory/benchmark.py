"""Contention benchmark against a freshly initialized repository."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from os import getpid
from statistics import median, quantiles
from threading import Barrier, get_ident
from time import perf_counter

from wintergrid.domain.inventory import Inventory, ReservationStatus
from wintergrid.domain.resources import Allocation, ResourceDemand, ResourceType

from .models import ReservationBatch, ReservationLine, Reserve
from .repository import Repository, RetryableStorageError
from .service import InsufficientDemand, InsufficientInventory, InventoryService, RetryExhausted

NOW = datetime(2026, 12, 17, 6, tzinfo=UTC)
RESOURCES = ("blanket", "winter-kit")


@dataclass
class _Sample:
    status: str
    started: float
    finished: float
    process_id: int
    thread_id: int
    retries: list[tuple[str, float | None, float]] = field(default_factory=list)


def _latency(values: list[float]) -> dict:
    percentiles = quantiles(values, n=100, method="inclusive")
    return {
        "p50": median(values),
        "p95": percentiles[94],
        "p99": percentiles[98],
        "max": max(values),
    }


def _peak_in_flight(samples: list[_Sample]) -> int:
    events = [(sample.started, 1) for sample in samples]
    events.extend((sample.finished, -1) for sample in samples)
    active = peak = 0
    for _, delta in sorted(events):
        active += delta
        peak = max(active, peak)
    return peak


def run_contention(
    repository: Repository, requests: int = 100, stock: int = 37, *, workers: int | None = None
) -> dict:
    if not __debug__:
        raise RuntimeError("benchmark reconciliation requires Python assertions")
    if not 2 <= requests or not 0 < stock <= requests:
        raise ValueError("benchmark requires 0 < stock <= requests and at least two requests")
    workers = requests if workers is None else workers
    if not 1 <= workers <= requests:
        raise ValueError("benchmark worker count must be between one and the request count")

    commands = prepare_contention(repository, requests, stock)
    service = InventoryService(repository)
    released_at = 0.0

    def release() -> None:
        nonlocal released_at
        released_at = perf_counter()

    barrier = Barrier(workers + 1, action=release)

    def submit(index: int, command: Reserve) -> _Sample:
        if index < workers:
            barrier.wait(timeout=30)
        return sample(service, command)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(submit, index, command) for index, command in enumerate(commands)]
        barrier.wait(timeout=30)
        results = [future.result() for future in futures]
    return reconcile_contention(repository, commands, results, stock, workers, released_at)


def sample(service: InventoryService, command: Reserve) -> _Sample:
    started = perf_counter()
    retries = []

    def observe_retry(reason: str, delay: float | None, slept: float) -> None:
        retries.append((reason, delay, slept))

    try:
        service.execute(command, observe_retry=observe_retry)
        result = "accepted"
    except (InsufficientDemand, InsufficientInventory):
        result = "stock_or_demand_rejected"
    except (RetryExhausted, RetryableStorageError):
        result = "contention_rejected"
    return _Sample(result, started, perf_counter(), getpid(), get_ident(), retries)


def prepare_contention(repository: Repository, requests: int, stock: int):
    service = InventoryService(repository)
    service.initialize(
        resources=tuple(
            ResourceType(id=r, name=r, unit="item", grams_per_unit=500, created_at=NOW)
            for r in RESOURCES
        ),
        inventories=tuple(
            Inventory(
                id=f"stock-{r}",
                collection_center_id="center",
                resource_id=r,
                received_quantity=stock if i == 0 else requests,
                created_at=NOW,
                updated_at=NOW,
            )
            for i, r in enumerate(RESOURCES)
        ),
        demands=tuple(
            ResourceDemand(
                id=f"demand-{r}",
                shelter_id="shelter",
                resource_id=r,
                requested_quantity=requests,
                created_at=NOW,
                updated_at=NOW,
            )
            for r in RESOURCES
        ),
    )

    return tuple(
        Reserve(
            operation_id=f"reserve-{i}",
            batch_id=f"batch-{i}",
            at=NOW,
            expires_at=NOW + timedelta(hours=1),
            lines=tuple(
                ReservationLine(
                    allocation=Allocation(
                        id=f"allocation-{i}-{resource}",
                        demand_id=f"demand-{resource}",
                        collection_center_id="center",
                        shelter_id="shelter",
                        resource_id=resource,
                        quantity=1,
                        created_at=NOW,
                    )
                )
                for resource in RESOURCES
            ),
        )
        for i in range(requests)
    )


def reconcile_contention(repository, commands, results, stock, workers, released_at):
    service = InventoryService(repository)
    requests = len(commands)
    elapsed = max(sample.finished for sample in results) - released_at
    counts = Counter(sample.status for sample in results)
    accepted = counts["accepted"]
    if accepted > stock:
        raise AssertionError(f"{accepted} reservations succeeded against {stock} available units")
    batches = {
        batch.id: batch
        for row in repository.scan("batch#")
        if (batch := ReservationBatch.model_validate_json(row.payload))
    }
    delivery_rows = {row.key for row in repository.scan("delivery#")}
    audit = service.audit()
    audit_ops = Counter(row.operation_id for row in audit)
    for command, sample in zip(commands, results, strict=True):
        successful = sample.status == "accepted"
        assert (command.batch_id in batches) == successful, command.batch_id
        if successful:
            batch = batches[command.batch_id]
            assert batch.allocations == tuple(line.allocation for line in command.lines)
        assert audit_ops[command.operation_id] == (len(RESOURCES) if successful else 0)
        assert all(
            (f"delivery#{line.allocation.id}" in delivery_rows) == successful
            for line in command.lines
        ), command.batch_id

    reconciliation = {}
    for resource in RESOURCES:
        inventory = service.stock("center", resource)
        balance = inventory.balance
        committed = {
            line.allocation.id
            for command, sample in zip(commands, results, strict=True)
            if sample.status == "accepted"
            for line in command.lines
            if line.allocation.resource_id == resource
        }
        assert {r.allocation.id for r in inventory.reservations} == committed
        assert (
            len(inventory.reservations) == len({r.id for r in inventory.reservations}) == accepted
        )
        assert all(r.status is ReservationStatus.RESERVED for r in inventory.reservations)
        assert {a.id for a in service.demand(f"demand-{resource}").allocations} == committed
        assert balance.available == inventory.received_quantity - accepted
        assert balance.reserved == accepted and balance.in_transit == balance.delivered == 0
        assert (
            balance.available + balance.reserved + balance.in_transit + balance.delivered
            == inventory.received_quantity
        )
        reconciliation[resource] = {
            "received": inventory.received_quantity,
            **balance.model_dump(),
            "version": inventory.version,
        }
    assert len(batches) == accepted and len(delivery_rows) == accepted * len(RESOURCES)
    assert len(audit) == accepted * len(RESOURCES)

    retries = [event for sample in results for event in sample.retries]
    backoffs = [(delay, slept) for _, delay, slept in retries if delay is not None]
    slept_by_request = [sum(slept for _, _, slept in sample.retries) * 1000 for sample in results]
    first_wave = [(sample.started - released_at) * 1000 for sample in results[:workers]]
    process_ids = sorted({sample.process_id for sample in results})
    return {
        "requests": requests,
        "workers": workers,
        "threads_used": len({(sample.process_id, sample.thread_id) for sample in results}),
        "process_ids": process_ids,
        "peak_in_flight": _peak_in_flight(results),
        "accepted": accepted,
        "rejected": requests - accepted,
        "rejected_by_reason": {
            reason: count for reason, count in sorted(counts.items()) if reason != "accepted"
        },
        "elapsed_seconds": elapsed,
        "requests_per_second": requests / elapsed,
        "accepted_per_second": accepted / elapsed,
        "latency_ms": _latency([(sample.finished - sample.started) * 1000 for sample in results]),
        "first_wave_start_delay_ms": _latency(first_wave)
        if workers > 1
        else {"max": first_wave[0]},
        "retryable_failures_by_type": dict(
            sorted(Counter(reason for reason, _, _ in retries).items())
        ),
        "retries": len(backoffs),
        "backoff_ms": {
            "scheduled_total": sum(delay for delay, _ in backoffs) * 1000,
            "observed_total": sum(slept for _, slept in backoffs) * 1000,
            "observed_per_request": _latency(slept_by_request),
        },
        "reconciliation": reconciliation,
        "audit_entries": len(audit),
        "over_allocations": 0,
        "negative_stock": 0,
        "duplicate_reservations": 0,
        "partial_failed_transactions": 0,
        "inventory_conservation_percent": 100,
    }
