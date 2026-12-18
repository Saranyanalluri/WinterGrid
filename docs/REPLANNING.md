# Disruption-aware replanning

P6 combines the P3 allocator, P4 router, and P5 inventory lifecycle. `ReplanningService` owns one plan per inventory namespace. Initialize P5 fixtures, initialize the service against the same repository, and validate incoming JSON with `EVENT_ADAPTER.validate_json` from `wintergrid.replanning.models`. Submit typed events with `process(event, expected_plan_version=...)`. `snapshot()` returns the operational head and active plan, `plan_version(version)` retrieves immutable route details, and `audit()` returns the durable event receipts and replanning results.

## Event handling and commitments

| Input | Replanning effect |
| --- | --- |
| `volunteer.cancelled`, `volunteer.unavailable` | Exclude the crew, reconsider their uncollected work, and flag cargo with unresolved custody for recovery. |
| `donation.received`, `inventory.changed` | Apply a sequenced donation with P5 or validate an already committed receipt or release notification. Consider demand for the resource or affected reservation. |
| `demand.changed`, `demand.urgency.changed`, `demand.opened` | Apply an absolute quantity or urgency revision or open a new request at a known shelter. Hold reductions below protected commitments pending reconciliation. |
| `travel.changed` | Update a directed matrix leg, including closure or reopening, and reconsider affected routes and shelter demand. |
| `reservation.released` | Cancel or expire a reservation with P5 lifecycle rules and reconsider its demand. |

The service uses the event ID for deduplication and rejects a different payload under the same ID. Version watermarks track each event stream, including each directed travel leg. Superseded events are recorded and ignored. An additive donation with a missing predecessor receives a durable deferred result and can be replayed after the gap closes. Operational time advances monotonically. A caller with a stale expected plan version receives an error. Replays of a committed event return its prior result.

Affected routes with uncollected reservations can be rebuilt. Other routes retain their bookings. Any route containing collected cargo or completed work is frozen, even when it also contains uncollected work. If disrupted cargo cannot safely continue, the head identifies the disabled route, volunteer, and allocations that need custody verification. P5 ledger balances, completed deliveries, and the original cargo custodian remain intact. Dispatch consumers must check the head's disabled routes and recovery status.

## Objective priorities and publication

P3 uses its urgency-weighted unmet demand objective and existing fairness and distance tie-breaks within the affected scope. P4 gives priority to urgency-weighted omitted quantity, then penalizes quantities assigned away from their previous crews, then minimizes matrix distance and vehicle count. Routing uses integer coefficient bounds so one unit at each higher priority outweighs all lower terms for the routing model. An independent route replay checks capacity, time windows and pickup precedence. P6 validates matching quantities, durable reservations and deliveries, unique vehicle and crew assignments, and exact preservation of frozen routes. The service protects urgency coverage and assignment stability when comparing a candidate with the surviving plan. Separate allocation and routing searches, indivisible lots, scope selection, and time limits constrain the result. The solver statuses identify the proof each solver actually obtained.

Replanning stages P5 effects in memory. Replacement reservations, inventory audit entries, the new immutable plan, the head revision, and the event receipt share one DynamoDB transaction. Conditional writes protect updated records and version checks fence unchanged batches relied on by the decision. Conflicts require a fresh read and candidate. An ambiguous acknowledgement is reconciled by reading the receipt. A definitive failed transaction leaves the previous state available for event replay. On a rejected solver candidate or oversized replacement the service retains the prior plan and can atomically record the disruption and any valid direct event effects. An unsafe prior plan is exposed as degraded or recovery-required. The repository enforces the action, item, and payload limits at commit. Transactions exceeding these bounds are rejected as a unit.

The result carries old and new plan versions, the triggering event and affected IDs, preserved batch IDs, changed vehicle IDs, released and newly reserved allocations, before and after metrics, native solver statuses, runtime, and a deterministic reason string. Use the plan versions to inspect complete changes to ordered stops. The persisted runtime ends before the commit. Benchmark wall time covers the full request including publication.

## Benchmark reproduction

Use Python 3.11 with the optimization and inventory extras and DynamoDB Local on loopback. The setup commands are in the inventory report. [Inventory setup](INVENTORY.md)

```powershell
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
$temp = Join-Path (Get-Location) ('test-results/p6-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q --basetemp $temp
.\.venv\Scripts\python.exe scripts/dev.py replanning benchmark --seed 42 --output test-results/p6-verified.json
```

On Linux, use `.venv/bin/python`, `WINTERGRID_RUN_DYNAMODB_TESTS=1`, and a fresh directory under `test-results/` for `--basetemp`. The benchmark creates and cleans its own local tables.

The synthetic seed-42 presets retain all 10, 50, and 200 shelters, all 2, 5, and 20 collection centers, and all 5, 15, and 50 volunteers, respectively. Each preset seeds one active demand assignment before timing. Fixture setup gets a separate 30-second allocation budget and runs once per preset. Each mode receives a verified copy of the exact records and the same typed volunteer unavailability event one second after setup. Full mode targets all eligible demand. Static mode records the disruption and disables the unsafe route while keeping its original reservations. Distances are Haversine-based route estimates in metres. Coverage counts executable planned quantities and completed quantities. Assignment changes count the quantity added, removed, or moved by demand. Preserved commitments count durable batch IDs. Raw output includes stock buckets, candidate metrics, and the starting snapshot fingerprint for each preset.

## Measured results

Windows with Python 3.11.9, OR-Tools 9.15.6755 and boto3 1.45.2 against DynamoDB Local. Latency is end to end for one event per mode. Incremental published version 3 from version 2 in each preset. Full and static kept version 2 and marked the affected assignment degraded. Incremental retained the starting weighted unmet demand, coverage and travel distance in each preset. The small result met the five-second target.

| Preset | Mode | Seconds | Weighted unmet | Coverage | Route m | Units changed | Commitments preserved | Allocation / routing |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Small | Incremental | 1.241 | 468 | 9/178 | 2,428 | 9 | 0 | OPTIMAL / FEASIBLE |
| Small | Full | 1.857 | 540 | 0/178 | 0 | 0 | 1 | OPTIMAL / FEASIBLE |
| Small | Static | 0.063 | 540 | 0/178 | 0 | 0 | 1 | Skipped |
| Medium | Incremental | 1.260 | 2,754 | 17/856 | 3,668 | 17 | 0 | OPTIMAL / FEASIBLE |
| Medium | Full | 3.954 | 2,890 | 0/856 | 0 | 0 | 1 | OPTIMAL / FEASIBLE |
| Medium | Static | 0.064 | 2,890 | 0/856 | 0 | 0 | 1 | Skipped |
| Large | Incremental | 1.901 | 11,070 | 4/3,453 | 2,246 | 4 | 0 | OPTIMAL / FEASIBLE |
| Large | Full | 2.596 | 11,102 | 0/3,453 | 0 | 0 | 1 | UNKNOWN / Skipped |
| Large | Static | 0.540 | 11,102 | 0/3,453 | 0 | 0 | 1 | Skipped |

Full candidates covered all 178 and 856 units in the small and medium presets, with projected distances of 79,641 m and 584,101 m. They required 115 and 545 atomic actions against the repository's 100-action limit. Neither candidate published. Large full allocation ran out of its search budget without a usable incumbent. The raw JSON distinguishes candidates from executable plans.

Every inventory ledger reconciled in all nine runs. Across all three modes, total received, available, and reserved were 194 / 185 / 9 for small, 940 / 923 / 17 for medium, and 3,798 / 3,794 / 4 for large. The benchmark fixtures had zero in transit or delivered. Integration tests exercised those buckets separately.

All 208 Pytest cases passed in 46.93 seconds with zero skips, including 16 P6 cases on DynamoDB Local and 12 P5 DynamoDB Local cases. The suite exercised concurrent version fencing, durable duplicate and out-of-order events, rollback and replay after an interrupted transaction, reconciliation after a lost acknowledgement, uncollected reservation replacement, completed and in-transit protection, and solver timeout and infeasibility. Pytest reported three native SWIG deprecation warnings. Ruff, pip check, Vitest 1/1, and the frontend production build passed.

## Known limits

- P4 delivery lots remain indivisible, the transport-scarcity heuristic can leave feasible work unserved, and the observed routing solutions have no global optimality proof.
- P6 uses a fixed layout with directed matrix overlays. New requests can refer to existing shelters. Dispatch and physical cargo handoff still require an external workflow.
- The benchmark starts from one active demand assignment per preset. Protection of completed deliveries, in-transit cargo and unaffected reservations is exercised separately in integration tests. Dense operational plans can reach the transaction limit even in an incremental replan.
- P5 admission coordination is process-local. DynamoDB transactions remain the correctness authority. Independent multi-process contention verification is scheduled for P14. [Roadmap](ROADMAP.md)
