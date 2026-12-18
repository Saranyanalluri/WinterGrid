"""Fixture loader and incremental, full, and static replay comparisons."""

from collections.abc import Callable
from datetime import timedelta
from hashlib import sha256
from time import perf_counter

from wintergrid.allocation import SolverConfig
from wintergrid.allocation.problem import URGENCY_WEIGHT
from wintergrid.domain.inventory import Inventory
from wintergrid.inventory import InventoryService, Repository
from wintergrid.inventory.repository import MAX_ACTIONS, Write
from wintergrid.scenarios import Preset, generate
from wintergrid.scenarios.schema import Urgency

from .models import Mode, UrgencyChanged, VolunteerUnavailable
from .service import ReplanningService


def load_fixture(repository: Repository, scenario) -> None:
    """Load a fresh benchmark namespace before any plan is published."""
    rows = InventoryService.initial_records(
        resources=scenario.resources,
        inventories=scenario.inventory,
        demands=tuple(item.request for item in scenario.demands),
    )
    for offset in range(0, len(rows), MAX_ACTIONS):
        repository.commit(rows[offset : offset + MAX_ACTIONS])


def verify_inventory(repository: Repository) -> dict:
    receipts = available = reserved = transit = delivered = count = 0
    for row in repository.scan("stock#"):
        ledger = Inventory.model_validate_json(row.payload)
        balance = ledger.balance
        if ledger.received_quantity != sum(balance.model_dump().values()):
            raise ValueError("inventory conservation failed during benchmark")
        count += 1
        receipts += ledger.received_quantity
        available += balance.available
        reserved += balance.reserved
        transit += balance.in_transit
        delivered += balance.delivered
    return {
        "ledgers": count,
        "received": receipts,
        "available": available,
        "reserved": reserved,
        "in_transit": transit,
        "delivered": delivered,
        "consistent": True,
    }


def compare_preset(
    preset: Preset, seed: int, factory: Callable[[], tuple[Repository, Callable]]
) -> dict:
    scenario = generate(preset, seed)
    results = {}
    demand = next(
        row
        for row in scenario.demands
        if row.request.requested_quantity > 0 and URGENCY_WEIGHT[row.urgency] < 8
    )
    source, cleanup = factory()
    try:
        load_fixture(source, scenario)
        setup = ReplanningService(
            source, scenario, "benchmark", allocation_config=SolverConfig(time_limit_seconds=30)
        )
        setup.initialize()
        common = dict(schema_version=1, correlation_id="benchmark")
        initial = setup.process(
            UrgencyChanged(
                event_id="seed-plan",
                aggregate_id=demand.request.id,
                aggregate_version=1,
                timestamp=scenario.metadata.as_of,
                payload=Urgency.CRITICAL,
                **common,
            )
        )
        head, plan = setup.snapshot()
        if not plan.routes:
            raise RuntimeError(
                f"{preset}: initial assignment failed: {initial.explanation} "
                f"(allocation={initial.allocation_status}, routing={initial.routing_status})"
            )
        event = VolunteerUnavailable(
            event_id="crew-unavailable",
            aggregate_id=plan.routes[0].route.volunteer_id,
            aggregate_version=1,
            timestamp=head.as_of + timedelta(seconds=1),
            payload="unavailable",
            **common,
        )
        rows = sorted(source.scan(""), key=lambda row: row.key)
    finally:
        cleanup()
    fixture_hash = sha256(repr(rows).encode()).hexdigest()
    for mode in Mode:
        repository, cleanup = factory()
        try:
            for offset in range(0, len(rows), MAX_ACTIONS):
                repository.commit(
                    tuple(Write(row, None) for row in rows[offset : offset + MAX_ACTIONS])
                )
            if sorted(repository.scan(""), key=lambda row: row.key) != rows:
                raise ValueError(f"{mode}: benchmark state differs from the initial snapshot")
            service = ReplanningService(repository, scenario, "benchmark")
            started = perf_counter()
            result = service.process(event, mode=mode, expected_plan_version=plan.version)
            wall_seconds = perf_counter() - started
            results[mode.value] = {
                **result.model_dump(mode="json"),
                "wall_seconds": wall_seconds,
                "inventory": verify_inventory(repository),
            }
        finally:
            cleanup()
    return {
        "preset": preset.value,
        "seed": seed,
        "starting_state_sha256": fixture_hash,
        "disruption": event.model_dump(mode="json"),
        "results": results,
    }
