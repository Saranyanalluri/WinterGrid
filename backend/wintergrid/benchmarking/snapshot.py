"""Read the released synthetic benchmark snapshot without running solvers."""

from functools import cache
from pathlib import Path
from typing import Literal

from wintergrid.domain.common import Quantity, Snapshot


class BenchmarkStat(Snapshot):
    count: Quantity
    min: float
    median: float
    max: float


class BenchmarkGroup(Snapshot):
    comparison: Literal["end-to-end", "disruption", "fixed-allocations"]
    workload: str
    event: str | None
    method: str
    runs: Quantity
    validated: Quantity
    dispositions: dict[str, Quantity]
    allocation_statuses: dict[str, Quantity]
    routing_statuses: dict[str, Quantity]
    stats: dict[str, BenchmarkStat]


class BenchmarkReport(Snapshot):
    version: str
    classification: Literal["synthetic"]
    seeds: tuple[Quantity, ...]
    travel: str
    environment: dict[str, str | int | None]
    run_count: Quantity
    summary: tuple[BenchmarkGroup, ...]


@cache
def released_report() -> BenchmarkReport | None:
    snapshot = Path(__file__).with_name("released.json")
    if not snapshot.is_file():
        return None
    return BenchmarkReport.model_validate_json(snapshot.read_bytes())
