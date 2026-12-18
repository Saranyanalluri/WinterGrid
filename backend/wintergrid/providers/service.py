"""Explicit provider refresh, persistent rate limits, and validated cached reads."""

import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from math import ceil, isfinite
from time import sleep
from urllib.parse import urlencode

from wintergrid.domain.common import Snapshot, UtcTimestamp
from wintergrid.inventory.repository import Record, Repository, Write, WriteConflict
from wintergrid.scenarios.travel import haversine_metres

from .models import (
    ProviderInputs,
    ProviderStatus,
    RefreshResult,
    RoadGeometry,
    Roads,
    Weather,
    WeatherRule,
)
from .transport import ROAD_HOST, WEATHER_HOST, ProviderError, fetch_json

DELHI = (28.6139, 77.2090)
WEATHER_FIELDS = {
    "temperature_2m": "\u00b0C",
    "apparent_temperature": "\u00b0C",
    "precipitation": "mm",
    "wind_speed_10m": "km/h",
}


class Permit(Snapshot):
    next_at: UtcTimestamp


def _save(repo, key, model, current):
    version = 1 if current is None else current.version + 1
    repo.commit(
        (
            Write(
                Record(key, version, model.model_dump_json()), current.version if current else None
            ),
        )
    )
    return version


def _number(value, low, high):
    if type(value) not in {float, int} or not isfinite(value) or not low <= value <= high:
        raise ValueError("invalid numeric provider response")
    return value


def _weather(body, now):
    if body["utc_offset_seconds"] != 0:
        raise ValueError("weather timestamp must be UTC")
    if any(body["current_units"].get(key) != unit for key, unit in WEATHER_FIELDS.items()):
        raise ValueError("unexpected weather units")
    if (
        abs(_number(body["latitude"], -90, 90) - DELHI[0]) > 0.5
        or abs(_number(body["longitude"], -180, 180) - DELHI[1]) > 0.5
    ):
        raise ValueError("weather result is outside the expected grid")
    current = body["current"]
    model_time = datetime.fromisoformat(current["time"])
    model_time = model_time.replace(tzinfo=UTC) if model_time.tzinfo is None else model_time
    if not now - timedelta(hours=2) <= model_time <= now + timedelta(minutes=30):
        raise ValueError("weather model time outside allowed window")
    measured = {key: _number(current[key], -100, 500) for key in WEATHER_FIELDS}
    return Weather(
        retrieved_at=now,
        expires_at=min(now + timedelta(minutes=30), model_time + timedelta(hours=2)),
        model_time=model_time,
        temperature_c=measured["temperature_2m"],
        apparent_c=measured["apparent_temperature"],
        precipitation_mm=measured["precipitation"],
        wind_kmh=measured["wind_speed_10m"],
    )


def _snapshots(waypoints, coordinates):
    if len(waypoints) != len(coordinates):
        raise ValueError("OSRM waypoint count differs from request")
    for waypoint, (lat, lon) in zip(waypoints, coordinates, strict=True):
        x, y = waypoint["location"]
        if haversine_metres(lat, lon, _number(y, -90, 90), _number(x, -180, 180)) > 1000:
            raise ValueError("OSRM snapped over one kilometre from the requested site")


def _cost_matrix(rows, bound):
    return tuple(
        tuple(None if value is None else ceil(_number(value, 0, bound)) for value in row)
        for row in rows
    )


def _roads(body, now, ids, coordinates):
    if body["code"] != "Ok" or body.get("fallback_speed_cells"):
        raise ValueError("OSRM table did not return road costs")
    _snapshots(body["sources"], coordinates)
    _snapshots(body["destinations"], coordinates)
    return Roads(
        retrieved_at=now,
        expires_at=now + timedelta(hours=24),
        site_ids=ids,
        metres=_cost_matrix(body["distances"], 1_000_000),
        seconds=_cost_matrix(body["durations"], 86_400),
    )


def _geometry(body, now, coordinates):
    if body["code"] != "Ok" or len(body["routes"]) != 1:
        raise ValueError("expected exactly one OSRM route")
    _snapshots(body["waypoints"], coordinates)
    route = body["routes"][0]
    if len(route["legs"]) != len(coordinates) - 1 or route["geometry"]["type"] != "LineString":
        raise ValueError("unexpected OSRM route geometry")
    points = tuple(
        (_number(lat, -90, 90), _number(lon, -180, 180))
        for lon, lat in route["geometry"]["coordinates"]
    )
    result = RoadGeometry(retrieved_at=now, expires_at=now + timedelta(hours=24), points=points)
    for idx in (0, -1):
        if haversine_metres(*coordinates[idx], *result.points[idx]) > 1000:
            raise ValueError("unexpected route geometry endpoints")
    return result


def _coords(values):
    return ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in values)


class Providers:
    def __init__(
        self,
        repository: Repository,
        *,
        clock=lambda: datetime.now(UTC),
        request=fetch_json,
        pause=sleep,
        weather=False,
        roads=False,
        rule=None,
    ):
        self.repo, self.clock, self.request, self.pause = repository, clock, request, pause
        self.weather_enabled, self.roads_enabled, self.rule = weather, roads, rule or WeatherRule()

    @classmethod
    def from_env(cls, repo, clock):
        return cls(
            repo,
            clock=clock,
            weather=os.getenv("WINTERGRID_OPEN_METEO") == "1",
            roads=os.getenv("WINTERGRID_OSRM_DEMO") == "1",
            rule=WeatherRule(
                apparent_c_at_most=float(os.getenv("WINTERGRID_COLD_THRESHOLD_C", "5")),
                urgency_steps=int(os.getenv("WINTERGRID_COLD_URGENCY_STEPS", "1")),
            ),
        )

    def _sites(self, scenario):
        sites = {
            site.id: (site.latitude_deg, site.longitude_deg)
            for site in (*scenario.centers, *scenario.shelters)
        }
        return scenario.travel.site_ids, tuple(sites[site] for site in scenario.travel.site_ids)

    def _road_key(self, scenario):
        ids, coordinates = self._sites(scenario)
        return "provider#roads#" + sha256(repr((ids, coordinates)).encode()).hexdigest()

    def _read(self, key, model):
        row = self.repo.get(key)
        return model.model_validate_json(row.payload) if row else None

    def _weather_value(self):
        return self._read("provider#weather#delhi", Weather) if self.weather_enabled else None

    def _roads_value(self, scenario):
        return self._read(self._road_key(scenario), Roads) if self.roads_enabled else None

    def status(self, scenario):
        roads = self._roads_value(scenario)
        return ProviderStatus(
            weather=self._weather_value(),
            roads=roads.provenance if roads is not None else None,
            as_of=self.clock(),
            weather_enabled=self.weather_enabled,
            roads_enabled=self.roads_enabled,
            rules=self.rule,
        )

    def inputs(self, scenario):
        now = self.clock()
        weather, roads = self._weather_value(), self._roads_value(scenario)
        return ProviderInputs(
            weather=weather
            if weather and weather.retrieved_at <= now < weather.expires_at
            else None,
            roads=roads if roads and roads.retrieved_at <= now < roads.expires_at else None,
            rule=self.rule,
        )

    def _permit(self, host):
        key = "provider#permit#" + host
        row = self.repo.get(key)
        now = self.clock()
        if row and Permit.model_validate_json(row.payload).next_at > now:
            return None
        permit = Permit(next_at=now + timedelta(seconds=60))
        try:
            version = _save(self.repo, key, permit, row)
        except WriteConflict:
            return None
        return Record(key, version, permit.model_dump_json())

    def _cooldown(self, permit, interval):
        try:
            _save(
                self.repo,
                permit.key,
                Permit(next_at=self.clock() + timedelta(seconds=interval)),
                permit,
            )
        except WriteConflict:
            pass

    def _refresh(self, key, model, host, path, parse):
        row = self.repo.get(key)
        if row:
            existing = model.model_validate_json(row.payload)
            if existing.retrieved_at <= self.clock() < existing.expires_at:
                return "cached"
        interval = 30 if host == WEATHER_HOST else 2
        for attempt in range(2):
            permit = self._permit(host)
            if permit is None:
                return "rate_limited" if not attempt else "unavailable"
            retry = False
            try:
                data = parse(self.request(host, path), self.clock())
            except ProviderError as exc:
                retry = attempt == 0 and exc.retryable and host == ROAD_HOST
                if not retry:
                    return "unavailable"
            except (ValueError, KeyError, TypeError, OverflowError):
                # Malformed responses are never cached or retried.
                return "unavailable"
            finally:
                self._cooldown(permit, interval)
            if retry:
                self.pause(interval)
                continue
            try:
                _save(self.repo, key, data, row)
            except WriteConflict:
                return "cached"
            return "refreshed"
        return "unavailable"

    def refresh(self, scenario, kind):
        if kind == "weather":
            path = "/v1/forecast?" + urlencode(
                {
                    "latitude": DELHI[0],
                    "longitude": DELHI[1],
                    "timezone": "UTC",
                    "current": ",".join(WEATHER_FIELDS),
                    "temperature_unit": "celsius",
                    "wind_speed_unit": "kmh",
                    "precipitation_unit": "mm",
                }
            )
            outcome = (
                self._refresh("provider#weather#delhi", Weather, WEATHER_HOST, path, _weather)
                if self.weather_enabled
                else "disabled"
            )
        elif not self.roads_enabled:
            outcome = "disabled"
        else:
            ids, coordinates = self._sites(scenario)
            if len(ids) > 24:
                outcome = "site_limit"
            else:
                path = (
                    "/routed-car/table/v1/driving/"
                    + _coords(coordinates)
                    + "?annotations=duration,distance&generate_hints=false"
                )
                outcome = self._refresh(
                    self._road_key(scenario),
                    Roads,
                    ROAD_HOST,
                    path,
                    lambda body, now: _roads(body, now, ids, coordinates),
                )
        return RefreshResult(status=self.status(scenario), outcome=outcome)

    def geometry(self, scenario, booked, *, refresh=False):
        if not self.roads_enabled or booked.basis.method != "osrm" or not booked.basis.road:
            return None, "disabled"
        road = booked.basis.road
        if road.expires_at <= self.clock():
            return None, "unavailable"
        ids, points = self._sites(scenario)
        sites = dict(zip(ids, points, strict=True))
        coordinates = tuple(sites[stop.site_id] for stop in booked.route.stops)
        if not 2 <= len(coordinates) <= 24:
            return None, "site_limit"
        signature = repr((coordinates, road.retrieved_at))
        key = "provider#geometry#" + sha256(signature.encode()).hexdigest()
        outcome = "cached"
        if refresh:
            path = (
                "/routed-car/route/v1/driving/"
                + _coords(coordinates)
                + (
                    "?alternatives=false&steps=false&overview=full&geometries=geojson"
                    "&continue_straight=false&generate_hints=false"
                )
            )
            outcome = self._refresh(
                key,
                RoadGeometry,
                ROAD_HOST,
                path,
                lambda body, now: _geometry(body, now, coordinates),
            )
        value = self._read(key, RoadGeometry)
        return (
            (value, outcome)
            if value and value.expires_at > self.clock()
            else (None, "missing" if outcome == "cached" else outcome)
        )
