"""Shared types and version handling for immutable domain snapshots."""

from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Quantity = Annotated[int, Field(strict=True, ge=0)]
PositiveQuantity = Annotated[int, Field(strict=True, gt=0)]
Version = Annotated[int, Field(strict=True, ge=1)]


def _parse_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise ValueError("use a timezone-aware datetime or ISO 8601 string")


UtcTimestamp = Annotated[
    AwareDatetime,
    BeforeValidator(_parse_timestamp),
    AfterValidator(lambda timestamp: timestamp.astimezone(UTC)),
]


class DomainError(ValueError):
    """A command would violate a domain invariant."""


class StaleVersionError(DomainError):
    """The caller's expected version does not match the supplied snapshot."""


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class Entity(Snapshot):
    id: Id
    created_at: UtcTimestamp


class Aggregate(Entity):
    version: Version = 1
    updated_at: UtcTimestamp

    @model_validator(mode="after")
    def _validate_timestamp_order(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at precedes created_at")
        return self

    def require_version(self, expected_version: int) -> None:
        if type(expected_version) is not int or self.version != expected_version:
            raise StaleVersionError(
                f"{self.id} has version {self.version}, expected {expected_version}"
            )

    def _evolve(self, *, expected_version: int, at: UtcTimestamp, **changes: object) -> Self:
        self.require_version(expected_version)
        values = self.model_dump(round_trip=True)
        values.update(changes, version=self.version + 1, updated_at=at)
        updated = type(self).model_validate(values)
        if updated.updated_at < self.updated_at:
            raise DomainError("command timestamp precedes the current snapshot")
        return updated
