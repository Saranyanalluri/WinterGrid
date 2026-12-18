"""External-response contract and transport-boundary regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from socket import AF_INET, SOCK_STREAM
from threading import Event

import pytest
from wintergrid.inventory.repository import InMemoryRepository
from wintergrid.providers.models import WeatherRule
from wintergrid.providers.service import DELHI, WEATHER_FIELDS, Providers
from wintergrid.providers.transport import ROAD_HOST, ProviderError, PublicConnection, fetch_json
from wintergrid.scenarios import Preset, generate
from wintergrid.scenarios.schema import Urgency

NOW = datetime(2026, 12, 17, 6, tzinfo=UTC)


def weather_payload(now):
    return {
        "utc_offset_seconds": 0,
        "latitude": DELHI[0],
        "longitude": DELHI[1],
        "current_units": WEATHER_FIELDS.copy(),
        "current": {
            "time": now.isoformat(timespec="minutes"),
            "temperature_2m": 6,
            "apparent_temperature": 5,
            "precipitation": 0,
            "wind_speed_10m": 12,
        },
    }


def waypoints(points):
    return [{"location": [lon, lat]} for lat, lon in points]


def test_weather_provenance_rule_and_expiry():
    now = NOW
    seen = []
    scenario = generate(Preset.SMALL, 42)

    def request(host, path):
        seen.append((host, path))
        return weather_payload(now)

    repo = InMemoryRepository()
    adapter = Providers(repo, clock=lambda: now, request=request, weather=True)
    assert adapter.refresh(scenario, "weather").outcome == "refreshed"
    assert adapter.refresh(scenario, "weather").outcome == "cached"
    reader = Providers(repo, clock=lambda: now, weather=True)
    current = reader.inputs(scenario).weather
    assert current.retrieved_at == now and current.expires_at == now + timedelta(minutes=30)
    rule = WeatherRule()
    assert rule.priority(Urgency.NORMAL, current) is Urgency.HIGH
    assert rule.priority(Urgency.CRITICAL, current) is Urgency.CRITICAL
    assert WeatherRule(urgency_steps=0).priority(Urgency.NORMAL, current) is Urgency.NORMAL
    assert WeatherRule(apparent_c_at_most=4).priority(Urgency.NORMAL, current) is Urgency.NORMAL
    now += timedelta(minutes=30)
    assert reader.inputs(scenario).weather is None
    assert reader.status(scenario).weather == current
    assert len(seen) == 1
    assert reader.inputs(scenario).rule.priority(Urgency.LOW, None) is Urgency.LOW


@pytest.mark.parametrize("fault", ["units", "old", "boolean", "location"])
def test_invalid_weather_never_cached_and_rate_shared(fault):
    body = weather_payload(NOW)
    if fault == "units":
        body["current_units"]["wind_speed_10m"] = "mph"
    elif fault == "old":
        body["current"]["time"] = (NOW - timedelta(hours=3)).isoformat()
    elif fault == "boolean":
        body["current"]["apparent_temperature"] = False
    else:
        body["latitude"] = 0
    scenario = generate(Preset.SMALL, 42)
    repo = InMemoryRepository()
    options = {"weather": True, "clock": lambda: NOW, "request": lambda *_: body}
    assert Providers(repo, **options).refresh(scenario, "weather").outcome == "unavailable"
    second = Providers(repo, **options)
    assert second.refresh(scenario, "weather").outcome == "rate_limited"
    assert second.status(scenario).weather is None


def test_concurrent_refresh_shares_an_inflight_permit_and_cooldown():
    repo = InMemoryRepository()
    scenario = generate(Preset.SMALL, 42)
    started, release = Event(), Event()
    now = NOW

    def request(*_):
        started.set()
        assert release.wait(5)
        raise ProviderError

    options = {"roads": True, "clock": lambda: now, "request": request}
    first, second = (Providers(repo, **options) for _ in range(2))
    with ThreadPoolExecutor() as pool:
        current = pool.submit(first.refresh, scenario, "roads")
        assert started.wait(5)
        try:
            now += timedelta(seconds=10)
            assert second.refresh(scenario, "roads").outcome == "rate_limited"
        finally:
            release.set()
        assert current.result(timeout=5).outcome == "unavailable"
    assert second.refresh(scenario, "roads").outcome == "rate_limited"
    now += timedelta(seconds=2)
    assert second.refresh(scenario, "roads").outcome == "unavailable"


@pytest.mark.parametrize(("transient", "attempts"), [(True, 2), (False, 1)])
def test_bounded_retry_and_offline_fallback(transient, attempts):
    now = NOW
    count = 0

    def request(host, path):
        nonlocal count
        assert host == ROAD_HOST and path.startswith("/routed-car/table/")
        count += 1
        raise ProviderError(retryable=transient)

    def pause(seconds):
        nonlocal now
        now += timedelta(seconds=seconds)

    adapter = Providers(
        InMemoryRepository(), clock=lambda: now, request=request, pause=pause, roads=True
    )
    scenario = generate(Preset.SMALL, 42)
    assert adapter.refresh(scenario, "roads").outcome == "unavailable"
    assert adapter.inputs(scenario).roads is None
    assert adapter.refresh(generate(Preset.MEDIUM, 42), "roads").outcome == "site_limit"
    assert count == attempts


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.254", "10.0.0.1", "::1", "224.0.0.1"])
def test_dns_rejects_disallowed_addresses_even_in_mixed_answers(monkeypatch, ip):
    def forbidden(*args, **kwargs):
        pytest.fail("must reject DNS result before creating a socket")

    monkeypatch.setattr(
        "socket.getaddrinfo",
        lambda *args, **kwargs: [
            (AF_INET, SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
            (AF_INET, SOCK_STREAM, 6, "", (str(ip_address(ip)), 443)),
        ],
    )
    monkeypatch.setattr("socket.socket", forbidden)
    with pytest.raises(ProviderError):
        PublicConnection(ROAD_HOST).connect()


@pytest.mark.parametrize(
    ("host", "path"),
    [
        ("127.0.0.1", "/routed-car/table/v1/driving/"),
        (ROAD_HOST, "https://localhost/routed-car/table/v1/driving/"),
        (ROAD_HOST, "/v1/forecast?"),
        (ROAD_HOST, "/routed-car/route/v1/driving/\r\nHost: localhost"),
    ],
)
def test_fixed_https_origin_and_path(monkeypatch, host, path):
    def forbidden(*args, **kwargs):
        pytest.fail("must reject invalid origin or path before network")

    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    with pytest.raises(ProviderError):
        fetch_json(host, path)
