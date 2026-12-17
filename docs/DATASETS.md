# Synthetic scenario datasets

The [demo dataset](../datasets/demo-small.json) is the `small` preset generated with seed `42`, schema version 1, and generator version 1.0.0. It contains fictional shelters, centers, volunteers, demand, stock, and a disruption. Coordinates are sampled within a deliberately simplified Delhi-area envelope. The names, locations, capacities, and quantities do not represent operational sites, people, observations, forecasts, or Delhi statistics.

## Generate and validate

Run these from the repository root after [setup](../README.md). On Windows, substitute `py -3.11` for `python3.11`.

```sh
python3.11 scripts/dev.py scenario generate --preset small --seed 42 --output datasets/demo-small.json
python3.11 scripts/dev.py scenario validate datasets/demo-small.json
```

Omitting `--output` writes UTF-8 JSON to standard output. An invalid file or configuration returns a nonzero status. The Python API is `wintergrid.scenarios.generate` and imports use `Scenario.model_validate_json`. `Scenario.model_json_schema()` exposes the structural schema. Import validation also checks relationships and preset-specific invariants.

For identical preset, seed, configuration, and generator version, output is deterministic on the supported Python 3.11 runtime. Seeds can range from 0 through 2⁶⁴−1. The metadata records the effective recipe inputs, synthesis provenance, and the fixed baseline time of 06:00 UTC on December 17, 2026. Events occur on the synthetic timeline after that baseline. Demand and volunteer events describe the next aggregate version, while the dataset preserves the pre-event snapshot.

## Presets

| Preset | Shelters / centers / volunteers | Case |
| --- | --- | --- |
| `small` | 10 / 2 / 5 | Small default input. |
| `medium` | 50 / 5 / 15 | Medium default input. |
| `large` | 200 / 20 / 50 | Large default input with a 220 × 220 travel matrix. |
| `critical-shortage` | 10 / 2 / 5 | Defaults to 15% inventory coverage by resource. At least one stock shortfall is required. |
| `volunteer-cancellation` | 10 / 2 / 5 | A baseline volunteer has a planned delivery and reserved stock. A subsequent cancellation names that assignment. |
| `demand-increase` | 10 / 2 / 5 | A subsequent event raises one existing request. |
| `insufficient-transport` | 10 / 2 / 5 | At least one indivisible demanded unit exceeds every vehicle’s capacity, even with multiple trips. |
| `reservation-conflict` | 10 / 2 / 5 | Two independent reservation attempts share the same expected stock version and each fits alone. The initial ledger records neither attempt. |
| `satisfiable` | 10 / 2 / 10 | The first center has sufficient stock. One direct trip per shelter fits the available workers, vehicle capacity, and estimated delivery deadlines. |
| `isolated-shelter` | 10 / 2 / 5 | One explicitly identified shelter is at least 25 km by Haversine distance from every center. |

The satisfiable check assumes each trip starts at the first center at the baseline time. Other factors such as service time and road access are outside the fixture. Shortage and transport infeasibility are properties of the supplied inputs. No optimizer was run.

## Configuration

Pass `--config path/to/config.json` to replace specific defaults. The following example defines one resource, uses critical urgency for all demands, stocks 80% of requested quantities, and sets the vehicle capacity range and estimate speed.

```json
{
  "resources": [
    {
      "id": "blanket",
      "name": "Blanket",
      "unit": "item",
      "grams_per_unit": 900,
      "min_demand": 4,
      "max_demand": 18
    }
  ],
  "urgency": [
    {"level": "critical", "weight": 1, "deadline_minutes": 120}
  ],
  "inventory_percent": 80,
  "vehicle_capacity": {"min_grams": 55000, "max_grams": 180000},
  "estimated_speed_kph": 25
}
```

Resource units are `item`, `kit`, or `pack`. Urgency levels are `low`, `normal`, `high`, and `critical`. Positive integer weights control selection frequency. Deadlines add the configured minutes to the demand creation time. Each shelter has one request per configured resource. Each center has one stock ledger per resource. In standard presets, the generator floors stock by resource before distributing it across centers. For `satisfiable`, stock is at the first center. For `reservation-conflict`, the contested ledger is set to fit either attempted reservation but not both. Settings that contradict a named preset fail validation.

Demand outstanding and inventory buckets are derived from the P1 snapshots. Distances use Haversine on a sphere of radius 6,371,000 metres, rounded to whole metres. Durations are **estimates** in seconds, rounded up using the declared constant speed, 25 km/h by default. The matrices share a site order of collection centers followed by shelters. These estimates omit road geometry, traffic, and weather effects. Generation and validation run offline with no external dataset, API, or AWS dependency.
