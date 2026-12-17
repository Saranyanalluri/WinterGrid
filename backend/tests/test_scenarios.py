import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from wintergrid.domain.common import StaleVersionError
from wintergrid.domain.delivery import VolunteerAvailability
from wintergrid.domain.events import DemandChanged, DisruptionSource, VolunteerCancelled
from wintergrid.scenarios import Preset, Scenario, ScenarioConfig, generate
from wintergrid.scenarios.schema import ISOLATION_METRES
from wintergrid.scenarios.travel import TravelMatrix, estimate_seconds, haversine_metres

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "datasets" / "demo-small.json"


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        (Preset.SMALL, (10, 2, 5)),
        (Preset.MEDIUM, (50, 5, 15)),
        (Preset.LARGE, (200, 20, 50)),
        (Preset.CRITICAL_SHORTAGE, (10, 2, 5)),
        (Preset.VOLUNTEER_CANCELLATION, (10, 2, 5)),
        (Preset.DEMAND_INCREASE, (10, 2, 5)),
        (Preset.INSUFFICIENT_TRANSPORT, (10, 2, 5)),
        (Preset.RESERVATION_CONFLICT, (10, 2, 5)),
        (Preset.SATISFIABLE, (10, 2, 10)),
        (Preset.ISOLATED_SHELTER, (10, 2, 5)),
    ],
)
def test_all_presets_are_valid_and_reproducible(preset, expected):
    scenario = generate(preset, 2026)
    encoded = scenario.model_dump_json()
    assert encoded == generate(preset, 2026).model_dump_json()
    assert Scenario.model_validate_json(encoded) == scenario
    assert (len(scenario.shelters), len(scenario.centers), len(scenario.volunteers)) == expected
    assert scenario.metadata.classification == "synthetic"
    assert scenario.metadata.as_of.tzinfo is UTC
    assert scenario.events[0].payload.source is DisruptionSource.SYNTHETIC
    assert all(
        site.name.startswith("Synthetic ") for site in (*scenario.shelters, *scenario.centers)
    )
    assert len(scenario.travel.site_ids) == expected[0] + expected[1]


def test_seed_boundaries_and_variation():
    first = generate(Preset.SMALL, 0)
    second = generate(Preset.SMALL, 2**64 - 1)
    assert first.shelters != second.shelters
    assert first.demands != second.demands
    for invalid in (-1, 2**64, True, "1"):
        with pytest.raises(ValidationError):
            generate(Preset.SMALL, invalid)


def test_haversine_reference_symmetry_and_duration_rounding():
    assert haversine_metres(28.6, 77.2, 28.6, 77.2) == 0
    assert haversine_metres(0, 0, 0, 1) == 111_195
    assert haversine_metres(0, 0, 0, 180) == 20_015_087
    assert haversine_metres(28.6, 77.2, 28.7, 77.3) == haversine_metres(28.7, 77.3, 28.6, 77.2)
    assert estimate_seconds(1000, 25) == 144
    assert estimate_seconds(1, 25) == 1
    assert estimate_seconds(0, 25) == 0
    with pytest.raises(ValueError, match="positive integer"):
        TravelMatrix.build((), 0)


def test_config_overrides_resource_urgency_stock_capacity_and_speed():
    config = ScenarioConfig.model_validate(
        {
            "resources": [
                {
                    "id": "thermal-pack",
                    "name": "Thermal pack",
                    "unit": "pack",
                    "grams_per_unit": 700,
                    "min_demand": 3,
                    "max_demand": 3,
                }
            ],
            "urgency": [{"level": "critical", "deadline_minutes": 45}],
            "inventory_percent": 0,
            "vehicle_capacity": {"min_grams": 1000, "max_grams": 1000},
            "estimated_speed_kph": 20,
        }
    )
    scenario = generate(Preset.SMALL, 17, config)
    assert [resource.id for resource in scenario.resources] == ["thermal-pack"]
    assert {item.request.outstanding_quantity for item in scenario.demands} == {3}
    assert {item.urgency for item in scenario.demands} == {"critical"}
    assert {item.delivery_deadline for item in scenario.demands} == {
        scenario.metadata.as_of + timedelta(minutes=45)
    }
    assert all(entry.balance.available == 0 for entry in scenario.inventory)
    assert {vehicle.capacity_grams for vehicle in scenario.vehicles} == {1000}
    assert scenario.travel.assumed_speed_kph == 20
    assert scenario.travel.duration_method == "estimated_constant_speed"


@pytest.mark.parametrize(
    "overrides",
    [
        {"resources": []},
        {"urgency": []},
        {"estimated_speed_kph": 0},
        {"inventory_percent": -1},
        {"vehicle_capacity": {"min_grams": 2, "max_grams": 1}},
        {"urgency": [{"level": "critical", "deadline_minutes": 0}]},
    ],
)
def test_config_rejects_out_of_range_settings(overrides):
    with pytest.raises(ValidationError):
        ScenarioConfig.model_validate(overrides)


def test_intentionally_infeasible_and_constructively_feasible_presets():
    shortage = generate(Preset.CRITICAL_SHORTAGE, 42)
    for resource in shortage.resources:
        assert sum(
            item.balance.available for item in shortage.inventory if item.resource_id == resource.id
        ) < sum(
            item.request.outstanding_quantity
            for item in shortage.demands
            if item.request.resource_id == resource.id
        )
    capacity = generate(Preset.INSUFFICIENT_TRANSPORT, 42)
    assert max(resource.grams_per_unit for resource in capacity.resources) > max(
        vehicle.capacity_grams for vehicle in capacity.vehicles
    )
    satisfiable = generate(Preset.SATISFIABLE, 42)
    assert len(satisfiable.shelters) == len(satisfiable.vehicles)
    for site_index, shelter in enumerate(satisfiable.shelters, start=len(satisfiable.centers)):
        loads = [
            row.request.requested_quantity
            * next(
                resource.grams_per_unit
                for resource in satisfiable.resources
                if resource.id == row.request.resource_id
            )
            for row in satisfiable.demands
            if row.request.shelter_id == shelter.id
        ]
        assert sum(loads) <= min(vehicle.capacity_grams for vehicle in satisfiable.vehicles)
        assert satisfiable.travel.duration_seconds[0][site_index] <= 7200


@pytest.mark.parametrize(
    ("preset", "config", "error"),
    [
        (Preset.CRITICAL_SHORTAGE, {"inventory_percent": 100}, "requires unmet stock"),
        (Preset.SATISFIABLE, {"inventory_percent": 0}, "requires stock"),
        (
            Preset.SATISFIABLE,
            {"urgency": [{"level": "critical", "deadline_minutes": 1}]},
            "every deadline",
        ),
        (
            Preset.INSUFFICIENT_TRANSPORT,
            {"vehicle_capacity": {"min_grams": 5000, "max_grams": 5000}},
            "unit too heavy",
        ),
        (Preset.VOLUNTEER_CANCELLATION, {"inventory_percent": 0}, "needs stock"),
    ],
)
def test_override_must_preserve_named_preset(preset, config, error):
    with pytest.raises(ValueError, match=error):
        generate(preset, 42, ScenarioConfig.model_validate(config))


def test_disruptions_reference_baseline_snapshots_and_increment_versions():
    cancelled = generate(Preset.VOLUNTEER_CANCELLATION, 8)
    event = next(event for event in cancelled.events if isinstance(event, VolunteerCancelled))
    volunteer = next(item for item in cancelled.volunteers if item.id == event.aggregate_id)
    assert volunteer.availability is VolunteerAvailability.ASSIGNED
    assert volunteer.active_delivery_id == cancelled.deliveries[0].id == event.payload.delivery_id
    assert event.aggregate_version == volunteer.version + 1
    assert sum(ledger.balance.reserved for ledger in cancelled.inventory) == 1

    increased = generate(Preset.DEMAND_INCREASE, 8)
    event = next(event for event in increased.events if isinstance(event, DemandChanged))
    demand = next(
        item.request for item in increased.demands if item.request.id == event.aggregate_id
    )
    assert event.payload.requested_quantity > demand.requested_quantity
    assert event.aggregate_version == demand.version + 1
    assert event.timestamp > increased.metadata.as_of


def test_conflict_attempts_are_individually_valid_and_cannot_both_reserve():
    scenario = generate(Preset.RESERVATION_CONFLICT, 42)
    conflict = scenario.reservation_conflict
    assert conflict is not None
    ledger = next(row for row in scenario.inventory if row.id == conflict.inventory_id)
    demands = {row.request.id: row.request for row in scenario.demands}
    committed = []
    candidates = []
    for attempt in conflict.attempts:
        demand = demands[attempt.allocation.demand_id].allocate(
            attempt.allocation,
            expected_version=attempt.expected_demand_version,
            at=scenario.metadata.as_of,
        )
        candidate = ledger.reserve(
            attempt.reservation_id,
            demand,
            attempt.allocation.id,
            expected_version=conflict.expected_inventory_version,
            expected_demand_version=demand.version,
            at=scenario.metadata.as_of,
        )
        assert candidate.balance.available == 0
        committed.append(demand)
        candidates.append(candidate)
    winner = candidates[0]
    rejected = conflict.attempts[1]
    second_demand = committed[1]
    with pytest.raises(StaleVersionError):
        winner.reserve(
            rejected.reservation_id,
            second_demand,
            rejected.allocation.id,
            expected_version=conflict.expected_inventory_version,
            expected_demand_version=second_demand.version,
            at=scenario.metadata.as_of,
        )
    with pytest.raises(ValidationError, match="exceeds received stock"):
        winner.reserve(
            rejected.reservation_id,
            second_demand,
            rejected.allocation.id,
            expected_version=winner.version,
            expected_demand_version=second_demand.version,
            at=scenario.metadata.as_of,
        )
    assert not ledger.reservations


def test_isolated_shelter_is_far_from_all_centers():
    scenario = generate(Preset.ISOLATED_SHELTER, 99)
    row = scenario.travel.site_ids.index(scenario.isolated_shelter_id)
    assert min(scenario.travel.distance_metres[row][: len(scenario.centers)]) >= ISOLATION_METRES


@dataclass(frozen=True)
class InvalidField:
    path: tuple[str | int, ...]
    value: object
    message: str


@pytest.mark.parametrize(
    "invalid",
    [
        InvalidField(("metadata", "schema_version"), 2, "schema_version"),
        InvalidField(("metadata", "classification"), "real", "classification"),
        InvalidField(("demands", 0, "request", "shelter_id"), "missing", "site/resource pair"),
        InvalidField(("shelters", 0, "id"), "shelter-002", "duplicate entity ID"),
        InvalidField(("demands", 0, "delivery_deadline"), "2026-12-16T06:00:00Z", "deadline"),
        InvalidField(("travel", "site_ids", 0), "missing", "travel site IDs"),
        InvalidField(("travel", "distance_metres", 0), [0], "square"),
        InvalidField(("travel", "duration_seconds", 0, 0), 1, "duration does not match"),
        InvalidField(("shelters", 0, "latitude_deg"), 30.6, "does not match site coordinates"),
        InvalidField(("events", 0, "payload", "source"), "manual", "events must be synthetic"),
    ],
)
def test_invalid_json_is_rejected(invalid):
    payload = json.loads(generate(Preset.SMALL, 42).model_dump_json())
    parent = payload
    for step in invalid.path[:-1]:
        parent = parent[step]
    parent[invalid.path[-1]] = invalid.value
    with pytest.raises(ValidationError, match=invalid.message):
        Scenario.model_validate_json(json.dumps(payload))


def test_cli_reproduces_checked_in_demo_and_rejects_invalid_json(tmp_path):
    def cli(*args):
        return subprocess.run(
            [sys.executable, "scripts/dev.py", "scenario", *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    destination = tmp_path / "generated scenario.json"
    generated = cli("generate", "--preset", "small", "--seed", 42, "--output", destination)
    assert generated.returncode == 0, generated.stderr
    assert destination.read_bytes() == DEMO.read_bytes()
    valid = cli("validate", DEMO)
    assert valid.returncode == 0, valid.stderr
    assert "Valid synthetic scenario small, seed 42" in valid.stdout
    destination.write_text('{"metadata": {"classification": "real"}}', encoding="utf-8")
    invalid = cli("validate", destination)
    assert invalid.returncode == 1
    assert "validation error" in invalid.stderr
