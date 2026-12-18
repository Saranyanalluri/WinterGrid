"""Repository contract and atomic in-memory test implementation."""

from collections.abc import Iterator
from dataclasses import dataclass
from threading import Lock
from typing import Protocol

from wintergrid.domain.common import DomainError

MAX_ACTIONS = 100
MAX_ITEM_BYTES = 400 * 1024
MAX_TRANSACTION_BYTES = 4 * 1024 * 1024


class StorageError(RuntimeError):
    """An inventory storage operation failed."""


class WriteConflict(StorageError):
    """A conditional transaction lost an optimistic concurrency race."""


class TransactionConflict(WriteConflict):
    """DynamoDB reported overlapping transactions."""


class RetryableStorageError(StorageError):
    """The storage operation can be retried."""


class AmbiguousWrite(RetryableStorageError):
    """The write may already have committed."""


class TransactionLimitError(DomainError):
    """An operation exceeds the atomic transaction limits."""


@dataclass(frozen=True)
class Record:
    key: str
    version: int
    payload: str
    operation_due: int | None = None

    @property
    def size(self) -> int:
        return len(self.key.encode("utf-8")) + len(self.payload.encode("utf-8")) + 128


@dataclass(frozen=True)
class Write:
    record: Record
    expected_version: int | None


@dataclass(frozen=True)
class VersionCheck:
    key: str
    expected_version: int


Action = Write | VersionCheck


def action_key(action: Action) -> str:
    return action.record.key if isinstance(action, Write) else action.key


def check_writes(writes: tuple[Action, ...]) -> None:
    if not 1 <= len(writes) <= MAX_ACTIONS:
        raise TransactionLimitError(f"atomic operation must contain 1–{MAX_ACTIONS} writes")
    if len({action_key(write) for write in writes}) != len(writes):
        raise ValueError("transaction writes must have distinct keys")
    sizes = [
        write.record.size if isinstance(write, Write) else len(write.key.encode("utf-8")) + 128
        for write in writes
    ]
    if max(sizes) > MAX_ITEM_BYTES or sum(sizes) > MAX_TRANSACTION_BYTES:
        raise TransactionLimitError("atomic operation exceeds the DynamoDB item or payload limit")
    for write in writes:
        if isinstance(write, VersionCheck):
            continue
        prior = write.expected_version or 0
        if write.record.version <= prior:
            raise ValueError("a write must advance its record version")


def check_reads(keys: tuple[str, ...]) -> None:
    if len(keys) > MAX_ACTIONS:
        raise TransactionLimitError(f"atomic read exceeds {MAX_ACTIONS} items")


class Repository(Protocol):
    def get(self, key: str) -> Record | None: ...
    def read(self, keys: tuple[str, ...]) -> dict[str, Record]: ...
    def commit(self, writes: tuple[Action, ...]) -> None: ...
    def scan(self, prefix: str) -> Iterator[Record]: ...


class InMemoryRepository:
    def __init__(self) -> None:
        self._records: dict[str, Record] = {}
        self._lock = Lock()

    def get(self, key: str) -> Record | None:
        with self._lock:
            return self._records.get(key)

    def read(self, keys: tuple[str, ...]) -> dict[str, Record]:
        check_reads(keys)
        with self._lock:
            records = {key: self._records[key] for key in keys if key in self._records}
        if sum(record.size for record in records.values()) > MAX_TRANSACTION_BYTES:
            raise TransactionLimitError("atomic read exceeds the DynamoDB payload limit")
        return records

    def commit(self, writes: tuple[Action, ...]) -> None:
        check_writes(writes)
        with self._lock:
            for write in writes:
                key = action_key(write)
                current = self._records.get(key)
                prior = current.version if current else None
                if prior != write.expected_version:
                    raise WriteConflict(f"record changed: {key}")
            self._records.update(
                (write.record.key, write.record) for write in writes if isinstance(write, Write)
            )

    def scan(self, prefix: str) -> Iterator[Record]:
        with self._lock:
            matches = sorted(
                (record for key, record in self._records.items() if key.startswith(prefix)),
                key=lambda record: record.key,
            )
        return iter(matches)
