# Comparative benchmarks

P13 measures WinterGrid on reproducible synthetic Delhi workloads. The benchmarks use offline Haversine distance in metres and travel time estimated at 25 km/h. They contain no live provider data or real shelter records.

## Frozen protocol

[Protocol](../backend/wintergrid/benchmarking/protocol.json) fixes the evaluation matrix before execution. Seeds 42 and 91 cover seven planning cases. The usual small, medium and large cases have 10/2/5, 50/5/15 and 200/20/50 shelters, centers and volunteers. Four more small cases use critical inventory shortage, insufficient transport, uniformly critical demand with a 120-minute deadline, and heterogeneous vehicle capacity from 1,700 to 3,800 grams. Every paired method receives the same scenario, compatibility rules, available stock, vehicle fleet, shift and deadlines. The raw output identifies the scenario hash.

FIFO, nearest-first and urgency-first each use the corresponding P3 allocation and P4 routing baselines. WinterGrid runs P3 CP-SAT and P4 RoutingModel. CP-SAT uses the scenario seed, one worker and a five-second total budget. Routing uses a 1.5-second budget, an eight-hour shift and a 60-second service time per stop. Native search time limits are wall-clock budgets, so solver stages or incumbents can vary with CPU scheduling and version. CSV and JSON preserve native stage results and incomplete runs.

The transport diagnostic first holds WinterGrid's allocations fixed across every routing method. The sensitivity run caps each routing lot at one unit through the existing lot builder. The original allocation IDs, resource quantities and stock totals stay fixed. A separate require-all diagnostic probes infeasibility; its mandatory-delivery constraint differs from the four comparable methods. Smaller lots can fit smaller vehicles, and may add visits, service overhead and search cost. This comparison changes packing and the routing search instance together. An observed difference does not prove how much of the result came from indivisibility versus search.

For disruptions, the runner publishes a seeded plan targeting the three highest-priority distinct shelter requests. It records one booking as delivered and another as in transit. Every strategy receives the same cloned DynamoDB Local snapshot and event for volunteer withdrawal, directed road closure, or demand increase. The source hash and typed event are included in the raw rows. Static applies the event but retains the prior assignments and disables unsafe routes. Full and incremental use the production P6 planner and its transaction limit and protection rules. The full strategy replans around frozen commitments. End-to-end planning latency includes allocation, routing and export validation. Replanning wall time includes the event operation and DynamoDB publication, with initial snapshot preparation, cloning and post-run audit outside that measurement.

## Measurement

- Urgency-weighted unmet demand uses P3 weights 1, 2, 4 and 8. Only validated delivery assignments count toward projected coverage. In disruptions, completed work is counted and coverage is removed for unsafe routes. A run can keep protected custody while losing executable coverage.
- Critical shelter fulfillment counts shelters whose positive critical requests are all covered. Fairness takes the minimum request coverage within each nonempty urgency group, then averages those minima with equal group weight. The result is in basis points from 0 to 10,000. Allocation-only scores are retained separately from post-routing metrics.
- Travel is executable vehicle-route distance including return to depot, distinct from quantity-weighted allocation distance. Allocation and routing validators check planner outputs. A separate replay audits persisted disruption plans, recomputes road costs and loads, checks vehicle and volunteer eligibility, delivery deadlines and frozen custody, and reconciles each inventory ledger.
- Assignment churn uses the production count of units removed, added or reassigned between crews. Physical delivery time was outside this test. Planning inventory figures show a projected reconciliation with no inventory writes; disruption cases use real transactions.
- Run status distinguishes publication, static retention, unchanged plans, atomic limits, missing solutions and runner errors. Rates and medians do not convert absent results to zero. A retained or degraded plan can still pass the applicable validation. No observed winner is treated as universally superior.

## Reproduce

Windows PowerShell, from the project root:

```powershell
docker compose up -d dynamodb
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_ENDPOINT = 'http://127.0.0.1:8000'
.\.venv\Scripts\python.exe scripts/dev.py benchmarking --output test-results/p13
```

On Linux use `export` for the corresponding variables and `.venv/bin/python`. Table creation and cleanup only target temporary local benchmark tables. The runner writes the protocol and observed host metadata before measured stages, then exports the result rows, summary, and three SVG charts to the output directory. Measured timings and report timestamps vary between runs.

## Artifacts

- [Raw JSON](benchmarks/raw.json) and [raw CSV](benchmarks/raw.csv) include each attempt, timings, bounds and failure dispositions.
- [Machine-readable report](../backend/wintergrid/benchmarking/released.json) includes median and range by workload, disruption and method. The coordinator-only Analytics workspace serves this frozen snapshot through `GET /api/v1/benchmarks`. It uses a separate request for current inventory reconciliation.
- [Planning chart](benchmarks/planning.svg), [disruption chart](benchmarks/disruptions.svg), and [transport-scarcity chart](benchmarks/transport.svg) show median weighted unmet demand and wall time. Exact statuses and samples are in the report and raw outputs.

## Measured results

The final run recorded **134 attempts** on Windows build 26300, an Intel Core i5-13420H with 12 logical processors, Python 3.11.9, OR-Tools 9.15.6755 and boto3 1.45.2. This includes 56 end-to-end comparisons, 24 transport diagnostics and 54 disruption runs. Independent validation matched the recorded route and stock accounting. The artifacts contain no unexplained validation errors. There were zero observed capacity or deadline violations across the validated outputs. All 54 persisted disruption states reconciled and preserved both protected bookings, one delivered and one in transit.

### Allocation and routing

Values are medians across the two seeds. Entries in the left block are urgency-weighted unmet units. Entries on the right are vehicle-route distance in kilometres. Lower distance can reflect lower coverage, so compare it with unmet demand and the raw per-seed coverage.

| Workload | FIFO unmet | Nearest unmet | Urgency unmet | WinterGrid unmet | FIFO km | Nearest km | Urgency km | WinterGrid km |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Small | 0 | 0 | 0 | 0 | 257.712 | 250.132 | 254.216 | 46.649 |
| Medium | 0 | 0 | 0 | 0 | 1,309.994 | 757.471 | 1,436.181 | 628.317 |
| Large | 0 | 0 | 0 | 0 | 4,919.114 | 1,445.460 | 4,779.735 | 3,201.990 |
| Resource scarcity | 571 | 543 | 491 | 491 | 51.730 | 21.220 | 51.173 | 24.983 |
| Transport scarcity | 456 | 356 | 402 | 355 | 914.730 | 866.270 | 899.628 | 877.347 |
| Critical demand | 40 | 36 | 40 | 0 | 249.370 | 225.573 | 249.370 | 47.895 |
| Mixed capacity | 282 | 132 | 157 | 94 | 735.327 | 726.087 | 733.015 | 679.465 |

WinterGrid covered all 10 critical shelters on both critical-demand seeds. Under resource scarcity its median fairness was 1,913 bps, compared with 1,250 for urgency-first at the same median weighted unmet demand. On seed 91 in that case, urgency-first fully covered two of five critical shelters, compared with one for WinterGrid. On both large cases every method covered all requests and nearest-first travelled less than WinterGrid.

WinterGrid's median end-to-end latency was 1.868 s small, 1.869 s medium and 6.671 s large. Small seed latencies were 2.200 s and 1.537 s. On both large seeds CP-SAT proved zero urgency-weighted unmet demand, then returned `UNKNOWN` during the fairness stage. The retained allocation incumbents validated, and P4 returned feasible routes. The other 12 WinterGrid allocations had proved optimal P3 objectives. None of the 14 end-to-end WinterGrid routes had a global routing optimality proof. Baseline and solver timing ranges are retained in the summary.

### Transport scarcity and lot size

In the 1,399 g fleet, a 1,400 g winter kit cannot fit any vehicle. On the same WinterGrid allocations, this rules out 49 units on seed 42 and 69 on seed 91. WinterGrid still left 43 and 38 one-unit blanket jobs unassigned, respectively. The best fixed-allocation baseline matched its coverage on each seed, and the unit-lot diagnostic matched it too. End to end, nearest-first covered 97 units to WinterGrid's 94 on seed 91. These cases expose both the hard resource-to-vehicle mismatch and search/time-window limits on work that is individually transportable. They do not show that the remaining jobs can all be scheduled.

On the mixed-capacity profile, one-unit lots increased the job counts from 75 to 178 and 83 to 201. At the same budget, WinterGrid coverage dropped from 149 to 100 and from 179 to 99. The additional service stops and larger search instance make splitting every lot a poor fit for these two runs. Smaller lots may still help particular vehicle or deadline combinations. The require-all diagnostic proved infeasibility in both 1,399 g cases from the input constraints, and returned native `ROUTING_FAIL` without proof in the two mixed-capacity cases. Those four results contain no route and are retained with their statuses.

The first preflight tried changing allocation identities, which created duplicate arcs and was correctly rejected in both seeds. The final diagnostic changes only the maximum lot quantity in the shared routing builder. [Preflight errors](benchmarks/preflight-errors.json)

### Disruptions

Each row summarizes six runs per strategy and workload, across two seeds and three events. Coverage is measured against the entire scenario, starting from a deliberately sparse operational plan. Travel counts executable routes. Incidents requiring recovery preserve cargo custody while limiting the service available from affected routes.

| Workload | Strategy | Median latency (s) | Max latency (s) | Median weighted unmet | Median units covered | Median route km |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Small | Static | 0.037 | 0.198 | 485 | 16 | 2.428 |
| Small | Full | 1.813 | 2.239 | 485 | 16 | 2.428 |
| Small | Incremental | 0.814 | 1.612 | 465 | 16 | 7.952 |
| Medium | Static | 0.068 | 0.072 | 2,774 | 8 | 7.746 |
| Medium | Full | 3.080 | 3.226 | 2,774 | 8 | 7.746 |
| Medium | Incremental | 1.636 | 1.670 | 2,766 | 11.5 | 8.756 |
| Large | Static | 0.149 | 0.184 | 11,030 | 19.5 | 4.627 |
| Large | Full | 11.683 | 12.100 | 11,030 | 19.5 | 4.627 |
| Large | Incremental | 1.775 | 2.219 | 11,008.5 | 30.5 | 5.685 |

Full replanning produced candidates requiring 103 to 2,171 actions, above the 100-action atomic transaction limit in all 18 cases. It retained the previous plan every time. Six full runs had a P3 `UNKNOWN` result with a usable incumbent. Incremental published in all 18 runs with six to 22 actions. Its assignment churn ranged from zero to 22 units, with a median of 4.5. Ten runs per strategy required recovery. Publication and recovery can occur together because the updated plan handles eligible work while protected assignments stay frozen. Incremental had 11 feasible and seven proven optimal routing outcomes for its restricted subproblems. Static and full publication outcomes had zero assignment churn.

## Limits

Two seeds and one host describe this run, with no confidence interval or production latency claim. The static and full comparison reflects the production transaction limit and sparse initial scope. Full recomputation could have a different coverage result if it could safely publish a wider plan. Routing uses Haversine geometry and estimated times at one speed. There was no live provider experiment in P13. The road-closure input blocks a directed leg in the synthetic matrix. The benchmark covers single disruptions from cloned state and leaves independent multi-process contention for P14.

## Regression verification

With real DynamoDB Local enabled and a fresh Git-ignored `--basetemp`, Pytest passed **248 tests in 73.14 s with zero skips** and three native SWIG deprecation warnings. Ruff, pip check, Vitest **30/30**, OpenAPI contract consistency and the TypeScript/Vite production build passed. The exported JSON and CSV contained 134 identical run keys. Pair hashes and event payloads matched, summary counts reconciled, and all three SVGs parsed.
