# Resource allocation

P3 uses Google OR-Tools CP-SAT to propose allocations from current inventory and demand snapshots. The allocator emits P1 `Allocation` values. It leaves inventory, demand, reservations, and deliveries untouched. [CP-SAT documentation](https://developers.google.com/optimization/cp/cp_solver)

## Run

After initial setup, install the pinned optional optimizer with `python3.11 scripts/dev.py setup --optimization`. On Windows, use `py -3.11` in place of `python3.11`. CI installs this extra so it can exercise the native solver tests. [OR-Tools release and Python wheels](https://pypi.org/project/ortools/9.12.4544/)

```sh
python3.11 scripts/dev.py allocation optimize datasets/demo-small.json --seed 42 --time-limit 3
python3.11 scripts/dev.py allocation compare datasets/demo-small.json --seed 42 --time-limit 3 --output comparison.json
```

Outputs are UTF-8 JSON and include synthetic scenario metadata, solver configuration, and validated result plans. Without OR-Tools, both commands report a dependency error and exit with status 2. The compare command still exports the three separately labelled baseline results. Each plan reports objective values, demand, allocated and unmet quantities by request and by urgency and resource, inventory coverage, source center IDs, and deterministic explanation codes. Coverage and inventory utilization are expressed in basis points and are null when their denominator is zero. Runtime is measured with a monotonic wall clock. For direct Python use, construct an `AllocationProblem` or call `AllocationProblem.from_scenario`.

## Model

Each integer variable `x[c,d]` is the quantity shipped from collection center `c` against request `d` for that request’s resource. P2 has one request per shelter and resource, so this is equivalent to a center–shelter–resource variable for scenario inputs. Centers must have an inventory ledger for the exact requested resource ID and a distance entry for that shelter. Missing compatible arcs receive no variable.

For each stock ledger, total new allocations are capped by its P1 available balance minus active demand commitments without an accounting reservation. The allocatable quantity bottoms at zero. Reserved, in-transit and delivered stock is already excluded from P1 available balance, so commitments accounted for by those reservations are counted once. A cancelled reservation whose demand commitment is still active is treated as an unreserved commitment until that demand reopens. For each request, total new allocations are capped by outstanding demand. The allocator expects a current, complete snapshot of the applicable commitments.

The objectives are applied in this order, each with integer coefficients.

1. **Minimize weighted unmet demand.** Multiply each outstanding unit left unallocated by its urgency weight. Low, normal, high, and critical use weights 1, 2, 4, and 8.
2. **Maximize fairness within comparable requests.** Group positive-outstanding requests by urgency and resource. For each group with at least two members, take the minimum per-request coverage `floor(10,000 × allocated / outstanding)`. Maximize the sum of these minima. In CP-SAT, an integer minimum variable for each group is bounded by every member’s fraction using `outstanding × group_minimum ≤ 10,000 × allocated`. An optimum can trade minimum coverage among groups while preserving the weighted-unmet proof.
3. **Minimize estimated allocation distance.** Sum `allocated quantity × center-to-shelter Haversine distance in metres`. The result is in resource-unit-metres. Trucks, consolidation, road geometry, travel time, and route distance are outside this objective.
4. **Minimize canonical arc-rank cost.** Rank active arcs by center ID and request ID, then minimize the quantity-weighted rank sum. Equal rank sums can still occur. The canonical variable order, fixed solver seed and single worker make completed runs repeatable on the same solver version. A wall-clock cutoff can change where an incomplete run stops.

Advance only after CP-SAT proves the current stage `OPTIMAL`. Add an equality with the independently scored integer objective, then start the next stage with the previous quantities as hints. `OPTIMAL` for the result means all four stages proved their optima. Each solver stage records its status and, when a solution exists, its value and the solver-reported bound. `FEASIBLE` ends the sequence with a validated incumbent and no unproven objective lock. `UNKNOWN`, `INFEASIBLE`, and `MODEL_INVALID` remain explicit statuses. When a later stage stops, the result can retain a plan from a preceding proved stage. With no validated incumbent, the report contains no plan. The all-zero allocation is feasible by design for valid hard constraints; supply shortage is expressed as unmet demand.

An independent validator reads P1 snapshots and the output allocations and checks IDs, resources, site references, dates, compatibility, and total demand and stock limits without CP-SAT variables. The report scores objectives from validated quantities. Explanation codes describe whether a request had outstanding demand, was fully allocated, or had compatible stock available, exhausted, or remaining. They make no counterfactual claim about why the solver selected a particular center.

## Baselines

| Baseline | Order |
| --- | --- |
| FIFO | Request creation timestamp, request ID, center ID. |
| Nearest-first | Shortest eligible center-to-shelter arc globally, then FIFO keys. |
| Urgency-first | Descending urgency weight, then FIFO keys. |

All three use the same candidate arcs and hard constraints and fill at most the remaining available quantity on each arc. They use the same validator and metrics as CP-SAT.

## Measured local results

Windows, Python 3.11.9, OR-Tools **9.15.6755** from the root virtual environment, scenario seed 42, solver seed 42, and one CP-SAT worker. The repository still pins OR-Tools 9.12.4544 for setup and CI. The pinned wheel was unavailable in this session. These measurements apply to the installed version.

The table reports one timed run per method and scenario under a 3-second solver budget, plus a longer large run. Each runtime includes method initialization, plan validation, and reporting. It excludes scenario parsing and CLI startup. All **28** exported plans across seven comparison files passed independent validation against their input snapshots. The objective tuples below use weighted unmet, fairness, allocation distance cost in resource-unit-metres, and arc-rank cost, in that order.

| Preset | Method | Status | Allocated / unmet | Objective tuple | Runtime (ms) |
| --- | --- | --- | ---: | --- | ---: |
| Small | CP-SAT | OPTIMAL | 178 / 0 | (0, 30,000, 1,025,365, 3,759) | 686.43 |
| Small | FIFO | FEASIBLE | 178 / 0 | (0, 30,000, 1,101,808, 3,439) | 0.92 |
| Small | Nearest-first | FEASIBLE | 178 / 0 | (0, 30,000, 1,072,719, 3,759) | 0.95 |
| Small | Urgency-first | FEASIBLE | 178 / 0 | (0, 30,000, 1,099,229, 3,439) | 0.90 |
| Medium | CP-SAT | OPTIMAL | 856 / 0 | (0, 80,000, 2,125,296, 202,625) | 1,063.16 |
| Medium | FIFO | FEASIBLE | 856 / 0 | (0, 80,000, 4,820,749, 195,525) | 4.51 |
| Medium | Nearest-first | FEASIBLE | 856 / 0 | (0, 80,000, 2,253,487, 200,725) | 4.64 |
| Medium | Urgency-first | FEASIBLE | 856 / 0 | (0, 80,000, 5,384,294, 195,525) | 5.27 |
| Large | CP-SAT | UNKNOWN, validated plan retained | 3,453 / 0 | (0, 80,000, 20,517,698, 13,994,784) | 2,624.18 |
| Large | FIFO | FEASIBLE | 3,453 / 0 | (0, 80,000, 19,908,119, 12,525,184) | 43.97 |
| Large | Nearest-first | FEASIBLE | 3,453 / 0 | (0, 80,000, 5,218,710, 13,648,384) | 74.87 |
| Large | Urgency-first | FEASIBLE | 3,453 / 0 | (0, 80,000, 19,910,175, 12,525,184) | 47.90 |
| Large, 30-second budget | CP-SAT | OPTIMAL | 3,453 / 0 | (0, 80,000, 4,739,177, 13,659,584) | 20,239.84 |

Small completed in **0.686 seconds** in the allocator and **1.427 seconds** end to end for the comparison CLI, meeting the three-second target. For small, medium, and the longer large run, all four stages reported `OPTIMAL` with matching objective values and bounds. Rescoring the exported plans reproduced each locked objective. At three seconds, large proved weighted unmet demand of zero, then returned `UNKNOWN` for fairness. The solver retained the validated result from the first stage. Distance and tie-breaking were unreached, and the retained plan's latter objective values are descriptive.

The critical-shortage CP-SAT run proved `(350, 2307, 57429, 389)` in 769.75 ms. Urgency-first matched the weighted-unmet optimum of 350 with fairness zero. FIFO and nearest-first had weighted unmet of 374 and 372. The satisfiable and isolated-shelter runs also proved all four stages. The raw reports in `test-results/p3-native/` include all methods for these scenarios and for the longer large run, with stage bounds and coverage and utilization breakdowns.

## Verification

All **137** tests passed with zero skips in 9.62 seconds. The native tiny-instance test matched the exhaustive oracle over 170 feasible allocations with objective tuple `(16, 5000, 13, 16)`. Timeout checks covered an exhausted initial budget with no incumbent, expiration after a proved stage with an incumbent, and the large benchmark's native `UNKNOWN` stage. Ruff, `pip check`, Vitest, and the frontend production build passed.

Use a fresh project-local temp directory for repeatable Windows verification. Git ignores `test-results/`, which also holds the benchmark exports.

```powershell
$wgBase = Join-Path (Get-Location) ('test-results/p3-pytest-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path 'test-results' -Force | Out-Null
.\.venv\Scripts\python.exe -m pytest -q --basetemp $wgBase
```
