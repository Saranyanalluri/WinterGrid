"""Offline straight-line travel estimates."""

from math import asin, cos, radians, sin, sqrt
from typing import Literal, Self

from pydantic import model_validator

from wintergrid.domain.common import Id, PositiveQuantity, Quantity, Snapshot
from wintergrid.domain.resources import CollectionCenter, Shelter

EARTH_RADIUS_METRES = 6_371_000

Site = Shelter | CollectionCenter


def haversine_metres(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> int:
    lat_a, lat_b = radians(lat_a), radians(lat_b)
    half_lat = (lat_b - lat_a) / 2
    half_lon = radians(lon_b - lon_a) / 2
    arc = sin(half_lat) ** 2 + cos(lat_a) * cos(lat_b) * sin(half_lon) ** 2
    return round(2 * EARTH_RADIUS_METRES * asin(sqrt(min(1.0, max(0.0, arc)))))


def estimate_seconds(distance_metres: int, speed_kph: int) -> int:
    numerator = distance_metres * 18
    denominator = speed_kph * 5
    return (numerator + denominator - 1) // denominator


class TravelMatrix(Snapshot):
    site_ids: tuple[Id, ...]
    distance_metres: tuple[tuple[Quantity, ...], ...]
    duration_seconds: tuple[tuple[Quantity, ...], ...]
    distance_method: Literal["haversine"] = "haversine"
    duration_method: Literal["estimated_constant_speed"] = "estimated_constant_speed"
    assumed_speed_kph: PositiveQuantity

    @model_validator(mode="after")
    def _validate_matrices(self) -> Self:
        count = len(self.site_ids)
        if count == 0 or len(set(self.site_ids)) != count:
            raise ValueError("travel matrix requires unique site IDs")
        for matrix in (self.distance_metres, self.duration_seconds):
            if len(matrix) != count or any(len(row) != count for row in matrix):
                raise ValueError("travel matrices must be square and match the site IDs")
        for i, distances in enumerate(self.distance_metres):
            if distances[i] != 0:
                raise ValueError("travel distances must have a zero diagonal")
            for j, distance in enumerate(distances):
                if distance != self.distance_metres[j][i]:
                    raise ValueError("travel distances must be symmetric")
                if self.duration_seconds[i][j] != estimate_seconds(
                    distance, self.assumed_speed_kph
                ):
                    raise ValueError("duration does not match the declared estimate method")
        return self

    @classmethod
    def build(cls, sites: tuple[Site, ...], speed_kph: int) -> Self:
        if type(speed_kph) is not int or speed_kph <= 0:
            raise ValueError("travel speed must be a positive integer")
        distances = tuple(
            tuple(
                haversine_metres(a.latitude_deg, a.longitude_deg, b.latitude_deg, b.longitude_deg)
                for b in sites
            )
            for a in sites
        )
        return cls(
            site_ids=tuple(site.id for site in sites),
            distance_metres=distances,
            duration_seconds=tuple(
                tuple(estimate_seconds(distance, speed_kph) for distance in row)
                for row in distances
            ),
            assumed_speed_kph=speed_kph,
        )
