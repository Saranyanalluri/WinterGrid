"""Stage P5 transactions locally and publish them under one real CAS."""

import base64
import zlib
from collections.abc import Iterator

from wintergrid.domain.common import Snapshot
from wintergrid.inventory.repository import (
    MAX_ACTIONS,
    Action,
    Record,
    Repository,
    VersionCheck,
    Write,
    WriteConflict,
    check_writes,
)

from .models import PublishedPlan


def record(key: str, model: Snapshot, version: int = 1) -> Record:
    return Record(key, version, model.model_dump_json())


def encode_plan(key: str, plan: PublishedPlan) -> Record:
    # Route stops are repetitive. Persist the full replayable routes compactly.
    payload = base64.b64encode(zlib.compress(plan.model_dump_json().encode())).decode("ascii")
    return Record(key, 1, payload)


def decode_plan(row: Record) -> PublishedPlan:
    return PublishedPlan.model_validate_json(zlib.decompress(base64.b64decode(row.payload)))


class StagedRepository:
    def __init__(self, parent: Repository) -> None:
        self.parent = parent
        self.original: dict[str, Record | None] = {}
        self.dirty: dict[str, Record] = {}

    def fork(self) -> "StagedRepository":
        child = StagedRepository(self.parent)
        child.original = self.original.copy()
        child.dirty = self.dirty.copy()
        return child

    def get(self, key: str) -> Record | None:
        return self.read((key,)).get(key)

    def read(self, keys: tuple[str, ...]) -> dict[str, Record]:
        missing = [key for key in keys if key not in self.original]
        # Reads are paged, not the final atomic publication. All changed records
        # and explicitly protected read dependencies are still checked at commit.
        for offset in range(0, len(missing), MAX_ACTIONS):
            page = missing[offset : offset + MAX_ACTIONS]
            rows = self.parent.read(tuple(page))
            self.original.update((key, rows.get(key)) for key in page)
        return {
            key: row for key in keys if (row := self.dirty.get(key, self.original[key])) is not None
        }

    def scan(self, prefix: str) -> Iterator[Record]:
        keys = {row.key for row in self.parent.scan(prefix)}
        keys.update(key for key in self.dirty if key.startswith(prefix))
        return iter(self.read(tuple(sorted(keys))).values())

    def commit(self, writes: tuple[Action, ...]) -> None:
        check_writes(writes)
        for write in writes:
            key = write.key if isinstance(write, VersionCheck) else write.record.key
            current = self.get(key)
            if (current.version if current else None) != write.expected_version:
                raise WriteConflict(f"staged record changed: {key}")
        self.dirty.update(
            (write.record.key, write.record) for write in writes if isinstance(write, Write)
        )

    def actions(self, guard: set[str]) -> tuple[Action, ...]:
        writes: list[Action] = [
            Write(row, old.version if (old := self.original[key]) else None)
            for key, row in sorted(self.dirty.items())
        ]
        writes.extend(
            VersionCheck(key, row.version)
            for key in sorted(guard - self.dirty.keys())
            if (row := self.original.get(key)) is not None
        )
        return tuple(writes)
