# Delivery routing

P4 turns a validated P3 allocation plan and a synthetic scenario snapshot into proposed pickup-and-delivery routes. It leaves inventory, reservations, delivery state, and volunteer records untouched. The proposal uses P1 resource units, vehicle capacities, and volunteer availability. Dispatch and persistence are later phases.

## Run

Install the pinned solver with `python3.11 scripts/dev.py setup --optimization`. On Windows, use `py -3.11` in place of `python3.11`.

```sh
python3.11 scripts/dev.py routing solve datasets/demo-small.json
python3.11 scripts/dev.py routing compare datasets/demo-small.json --output comparison.json
python3.11 scripts/dev.py allocation optimize datasets/demo-small.json --output allocation.json
python3.11 scripts/dev.py routing solve datasets/demo-small.json --allocations allocation.json
```

`solve` runs RoutingModel. `compare` adds all three baselines against the same allocations. The command defaults to running P3 first, and `--allocations` accepts a previously exported P3 report for the same scenario. Every imported allocation is revalidated against the supplied scenario's available and committed stock and outstanding demand. If P3 returns a validated incumbent without proving every objective, P4 uses that incumbent and preserves its P3 status in the output. If P3 returns no plan, routing reports the source failure.

`--time-limit` sets the routing budget in seconds. `--allocation-time-limit` sets the P3 budget and `--seed` sets the P3 seed. `--shift-seconds` and `--service-seconds` default to 28,800 and 60. Optional `--windows` accepts a JSON array of `{"demand_id":"...","opens_at":"...","closes_at":"..."}` objects with offset-aware timestamps. A supplied close time can tighten the P3 delivery deadline. `--require-all` makes every lot mandatory. For optional routing, an unassigned quantity is a valid outcome and appears explicitly in JSON.

## Constraints and assumptions

- Sort vehicles and volunteers by ID, pair by position, and include only pairs whose volunteer is available. Assign vehicle home centers by cyclic order over center IDs. Each paired vehicle starts and returns empty to its home center within the shift. A route can pick up at other centers.
- Each P3 allocation is deterministically split into lots sized to fit the largest individually eligible vehicle. The tail can be smaller. Lots retain their allocation, resource, unit, and quantity. A lot travels as a whole on one vehicle. The fixed partition can limit assignment opportunities for smaller vehicles.
- The pickup and delivery pair share activity and vehicle variables. A stop-order dimension enforces strict pickup precedence even with zero-distance arcs. A signed-load dimension adds grams at pickup, subtracts them at delivery, and bounds the live load by vehicle capacity. The same vehicle can carry multiple lots and return to a center for another pickup.
- A delivery's service must start on or after its opening time and finish by the hard deadline. Vehicles may wait. Pickup availability starts at the scenario timestamp. A direct-trip feasibility check uses the duration matrix and, when needed, an optimistic shortest-path bound. This avoids ruling out a lot based solely on rounding of a direct arc. Each depot departure starts at the snapshot time and each route has one shift.
- Distance is Haversine in whole metres, including travel to pickups and back to the depot. Duration is estimated in seconds from the supplied constant-speed matrix, with waits and service added. A total duration is the sum across used vehicles. Road geometry, disruptions, traffic, and weather are outside the routing model.

The exporter records crew assignments and quantities per allocation, ordered stops, travel and service timestamps, live loads, totals, and unassigned reasons. Reasons distinguish unavailable volunteers, a unit heavier than every eligible vehicle, unreachable time bounds, a lot left out of a feasible plan, and search or model failure. An independent validator replays exported stops against the input matrix and resource weights. It checks crew eligibility, pick-before-drop order, hard windows, shift bounds, report totals, no duplicate lot delivery, and assigned plus unassigned quantities for each allocation. It uses neither RoutingModel variables nor native arrival times. The solver's reported objective is also checked against the independently reconstructed route.

## Objective and statuses

The native scalar objective prioritizes weighted undelivered quantities, then total distance, then the number of used vehicles. The per-unit urgency weights are the P3 values 1, 2, 4, and 8. An optional pair pays one disjunction penalty when omitted. Statically blocked lots are excluded from the decision model and contribute a constant to reported weighted unassigned demand.

Let `J` be the number of modeled lots, `V` the available vehicle count, and `M` the largest distance in the matrix. Across all used routes there are at most `2J + V` traveled legs. Set `Dmax = (2J + V) * M`, `a = V + 1`, and `b = a * Dmax + V + 1`. Minimize `b * weighted_undelivered + a * distance_metres + vehicles_used`. One metre outweighs any possible change in vehicle count. One weighted undelivered unit outweighs the maximum combined distance and vehicle charge. The implementation rejects bounds above its conservative signed-integer limit of `2^62 - 1`. These coefficients establish the objective hierarchy within the model and fixed lot partition. Global lexicographic optimality requires a native optimality proof.

The search starts from the best independently validated baseline under that same objective order when a usable seed exists. It then uses RoutingModel local search within the remaining budget. A validated seed can be retained when search times out or returns a worse feasible plan. `ROUTING_SUCCESS` and `ROUTING_PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED` report `FEASIBLE`. Only native `ROUTING_OPTIMAL` or a trivial model with no eligible lots reports `OPTIMAL`. `ROUTING_FAIL_TIMEOUT` or a locally exhausted budget reports `TIMEOUT` and can include a validated seed. `INFEASIBLE` requires native proof or an individually impossible mandatory lot. `ROUTING_FAIL` without proof reports `FAILURE`. [OR-Tools pickup and delivery constraints](https://developers.google.com/optimization/routing/pickup_delivery), [OR-Tools routing search statuses](https://developers.google.com/optimization/routing/routing_options)

## Baselines

| Method | Selection rule |
| --- | --- |
| FIFO | Process oldest demand first, using stable request and center IDs to break ties. Append each feasible lot to the first eligible vehicle. |
| Nearest-neighbor | For each vehicle, repeatedly take the closest feasible next pickup from its current location, with stable lot order for ties. |
| Urgency-first | Process higher urgency weights first, then FIFO order, and append to the first eligible vehicle. |

All baselines send a pickup directly to its delivery before attempting the next lot. The solver can interleave stops. All methods use the same eligibility, capacity, shift, and hard delivery windows and the same validator.

## Measured local results

Windows, Python 3.11.9, and OR-Tools 9.15.6755. Seed 42 for the scenarios and allocation. P3 received three seconds. The P4 budget is shown per scenario below. All 20 exported plans were independently replayed against their input scenario and checked for quantity conservation. JSON artifacts, scenario data, and measured CLI wall times are under `test-results/p4-routing/`.

| Scenario | P4 budget (s) | P3 status | All-method CLI wall time (s) |
| --- | ---: | --- | ---: |
| small | 1.5 | OPTIMAL | 3.009 |
| medium | 2.5 | OPTIMAL | 4.334 |
| large | 5 | UNKNOWN | 9.099 |
| insufficient-transport | 2.5 | OPTIMAL | 4.280 |
| volunteer-cancellation | 1.5 | OPTIMAL | 2.938 |

The small allocation-to-routing comparison completed in **3.009 seconds** end to end, including all baselines, within the five-second target. Large routed a validated P3 incumbent after P3 returned `UNKNOWN`. The five native routing results were feasible and none carried a global optimum proof. Small and volunteer-cancellation returned `ROUTING_SUCCESS`. Medium, large, and insufficient-transport returned `ROUTING_PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED`.

| Scenario | Method | Status | Assigned / unassigned | Weighted unassigned | Haversine (m) | Estimated duration (s) | Vehicles | Method ms |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| small | routing-model | FEASIBLE | 178 / 0 | 0 | 49,547 | 9,659 | 1 | 1502.48 |
| small | fifo | FEASIBLE | 178 / 0 | 0 | 249,588 | 38,477 | 2 | 2.52 |
| small | nearest-neighbor | FEASIBLE | 178 / 0 | 0 | 243,957 | 37,665 | 2 | 2.70 |
| small | urgency-first | FEASIBLE | 178 / 0 | 0 | 251,174 | 38,705 | 2 | 2.18 |
| medium | routing-model | FEASIBLE | 856 / 0 | 0 | 445,403 | 77,051 | 5 | 2509.74 |
| medium | fifo | FEASIBLE | 856 / 0 | 0 | 831,348 | 132,666 | 6 | 11.40 |
| medium | nearest-neighbor | FEASIBLE | 856 / 0 | 0 | 603,595 | 99,858 | 5 | 18.34 |
| medium | urgency-first | FEASIBLE | 856 / 0 | 0 | 917,569 | 145,080 | 6 | 11.00 |
| large | routing-model | FEASIBLE | 3,453 / 0 | 0 | 3,306,941 | 528,353 | 22 | 5058.97 |
| large | fifo | FEASIBLE | 3,453 / 0 | 0 | 5,077,602 | 783,330 | 28 | 43.16 |
| large | nearest-neighbor | FEASIBLE | 3,453 / 0 | 0 | 3,413,008 | 543,638 | 22 | 98.29 |
| large | urgency-first | FEASIBLE | 3,453 / 0 | 0 | 5,029,274 | 776,374 | 28 | 43.73 |
| insufficient-transport | routing-model | FEASIBLE | 87 / 91 | 184 | 908,186 | 141,276 | 5 | 2507.26 |
| insufficient-transport | fifo | FEASIBLE | 72 / 106 | 252 | 906,966 | 139,286 | 5 | 5.59 |
| insufficient-transport | nearest-neighbor | FEASIBLE | 74 / 104 | 236 | 905,246 | 139,292 | 5 | 11.28 |
| insufficient-transport | urgency-first | FEASIBLE | 86 / 92 | 186 | 902,414 | 140,324 | 5 | 6.35 |
| volunteer-cancellation | routing-model | FEASIBLE | 177 / 0 | 0 | 43,844 | 8,837 | 2 | 1501.16 |
| volunteer-cancellation | fifo | FEASIBLE | 177 / 0 | 0 | 250,566 | 38,617 | 2 | 1.89 |
| volunteer-cancellation | nearest-neighbor | FEASIBLE | 177 / 0 | 0 | 244,647 | 37,766 | 2 | 2.02 |
| volunteer-cancellation | urgency-first | FEASIBLE | 177 / 0 | 0 | 256,724 | 39,504 | 2 | 1.93 |

The insufficient-transport run left 49 units unassigned because an individual unit exceeded every available vehicle's capacity. The other 42 unassigned units belonged to eligible lots that the feasible search result did not select. The volunteer-cancellation snapshot retained an existing assignment, so P4 excluded that busy volunteer.

## Regression

P3 passed all 137 tests after the dependency update. The full P4 regression passed 150 Pytest tests in 14.27 seconds with a fresh project-local `--basetemp` under the ignored `test-results/` directory. Ruff, Ruff formatting for changed Python files, `pip check`, Vitest, and the TypeScript/Vite build passed.
