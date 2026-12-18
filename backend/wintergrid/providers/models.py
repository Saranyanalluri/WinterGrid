"""Validated provider results, provenance, and planning inputs."""

from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from wintergrid.domain.common import Id, Quantity, Snapshot, UtcTimestamp
from wintergrid.scenarios.schema import Urgency

Source = Literal["open_meteo", "osrm"]
Coordinate = tuple[
    Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)],
    Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)],
]
Temperature = Annotated[float, Field(ge=-100, le=80, allow_inf_nan=False)]


class Provenance(Snapshot):
    source: Source
    retrieved_at: UtcTimestamp
    expires_at: UtcTimestamp

    @model_validator(mode="after")
    def valid_window(self) -> Self:
        if self.expires_at <= self.retrieved_at:
            raise ValueError("expiry must follow retrieval")
        return self


class Weather(Provenance):
    source: Literal["open_meteo"] = "open_meteo"
    model_time: UtcTimestamp
    temperature_c: Temperature
    apparent_c: Temperature
    precipitation_mm: Annotated[float, Field(ge=0, le=500, allow_inf_nan=False)]
    wind_kmh: Annotated[float, Field(ge=0, le=400, allow_inf_nan=False)]


class Roads(Provenance):
    source: Literal["osrm"] = "osrm"
    site_ids: tuple[Id, ...]
    metres: tuple[tuple[Quantity | None, ...], ...]
    seconds: tuple[tuple[Quantity | None, ...], ...]

    @property
    def provenance(self) -> Provenance:
        return Provenance(
            source=self.source, retrieved_at=self.retrieved_at, expires_at=self.expires_at
        )

    @property
    def unreachable(self) -> frozenset[tuple[str, str]]:
        return frozenset(
            (self.site_ids[i], self.site_ids[j])
            for i, row in enumerate(self.seconds)
            for j, seconds in enumerate(row)
            if seconds is None
        )

    @model_validator(mode="after")
    def valid_matrix(self) -> Self:
        size = len(self.site_ids)
        if not 2 <= size <= 24 or len(set(self.site_ids)) != size:
            raise ValueError("road matrix requires two to 24 distinct sites")
        for matrix in (self.metres, self.seconds):
            if len(matrix) != size or any(len(row) != size for row in matrix):
                raise ValueError("road matrix dimensions differ from the sites")
            if any(matrix[i][i] != 0 for i in range(size)):
                raise ValueError("nonzero road matrix diagonal")
        for metres, seconds in zip(self.metres, self.seconds, strict=True):
            if any((a is None) != (b is None) for a, b in zip(metres, seconds, strict=True)):
                raise ValueError("road matrix reachability differs by metric")
        return self


class RoadGeometry(Provenance):
    source: Literal["osrm"] = "osrm"
    points: Annotated[tuple[Coordinate, ...], Field(min_length=2, max_length=6000)]


class RouteBasis(Snapshot):
    method: Literal["haversine", "osrm", "mixed_matrix"] = "haversine"
    road: Provenance | None = None


class WeatherRule(Snapshot):
    apparent_c_at_most: Temperature = 5
    urgency_steps: Annotated[int, Field(strict=True, ge=0, le=2)] = 1

    def priority(self, base: Urgency, observation: Weather | None) -> Urgency:
        if observation is None or observation.apparent_c > self.apparent_c_at_most:
            return base
        levels = list(Urgency)
        return levels[min(len(levels) - 1, levels.index(base) + self.urgency_steps)]


@dataclass(frozen=True)
class ProviderInputs:
    weather: Weather | None = None
    roads: Roads | None = None
    rule: WeatherRule = WeatherRule()


class ProviderStatus(Snapshot):
    weather: Weather | None = None
    roads: Provenance | None = None
    as_of: UtcTimestamp
    weather_enabled: bool = False
    roads_enabled: bool = False
    rules: WeatherRule = WeatherRule()


class RefreshResult(Snapshot):
    status: ProviderStatus
    outcome: Literal["cached", "refreshed", "disabled", "rate_limited", "unavailable", "site_limit"]
