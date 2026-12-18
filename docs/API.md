# Backend REST API

FastAPI serves `/api/v1` on the local backend. The [exported OpenAPI contract](openapi.json) is the frontend reference. While the server is running, use `/docs` and `/openapi.json`. The legacy frontend health check continues to use `/api/health`.

## Local setup

Use Python 3.11 and DynamoDB Local. The API requirements are installed by development setup. Pass `--optimization` to install OR-Tools. Initialize a dedicated demo table using the P5 utility. [DynamoDB Local setup](INVENTORY.md)

```powershell
python scripts/dev.py setup --optimization
docker compose up -d
$env:WINTERGRID_DYNAMODB_TABLE = 'wintergrid-api-demo'
.\.venv\Scripts\python.exe scripts/dev.py inventory init
$env:WINTERGRID_DEMO_AUTH = '1'
$env:WINTERGRID_CORS_ORIGINS = 'http://localhost:5173'
$token = [guid]::NewGuid().ToString('N')
$env:WINTERGRID_DEMO_TOKENS = @{ $token = @{ role = 'coordinator'; subject = 'local-coordinator' } } | ConvertTo-Json -Compress
.\.venv\Scripts\python.exe scripts/dev.py api
```

On Linux, use the same launcher with `.venv/bin/python` and export the configuration as shell variables. Keep bearer tokens in the process environment. Configure `WINTERGRID_API_ALLOCATION_SECONDS` and `WINTERGRID_API_ROUTING_SECONDS` for a budget between 0 and 60 seconds per solver. The defaults are 3 and 1 seconds. Zero is useful for testing timeout behavior.

## Endpoints

All paths below use `/api/v1`. Collection endpoints accept `offset` and `limit` and return `items` and a nullable `next_offset`. The default limit is 25 and the maximum is 100. Use the OpenAPI schemas for required versions, quantities, IDs, and UTC timestamps.

| Method and path | Access and behavior |
| --- | --- |
| GET `/health`, `/ready` | Public service liveness and DynamoDB table readiness. Readiness separately reports whether the demo is initialized. |
| POST `/demo` | Local demo coordinator. Seeds one synthetic preset into its table and persists the operation ID. Retry the same request if interrupted. |
| GET `/dashboard`, `/metrics`, `/inventory` | Coordinator. Plan overview and stock reconciliation in available, reserved, in-transit, and delivered units. |
| GET `/shelters`, `/shelters/{entity_id}`, `/demands` | Coordinator or shelter owner. Demand summaries give requested and outstanding quantities plus the current version. |
| GET `/volunteers`, `/volunteers/{entity_id}` | Coordinator or volunteer owner. Availability reflects processed disruptions. |
| POST `/plans` | Coordinator. Submit an initial scoped plan with an operation ID, expected version, and 1–50 demand IDs. |
| GET `/plans/current`, `/plans`, `/plans/{version}` | Coordinator. Read plan status, version history, disabled vehicles, and route counts. |
| GET `/routes`, `/routes/{vehicle_id}` | Coordinator or assigned volunteer. Read ordered stops, booking IDs, and whether a route is disabled. |
| GET `/operations-map` | Coordinator. Read the planning head, locations, stock, request urgency and completed quantities, route commitments, recovery alerts, and event watermarks. Distances are planning matrix estimates. |
| GET `/portal/shelter` | Shelter. Read the caller's requests, urgency, deliveries, receipt observations, and recent activity. `expected_at` and `completed_at` use scenario time. `receipt_recorded_at` is the server timestamp recorded with the shelter confirmation. |
| POST `/portal/shelter/requests` | Shelter. Submit a requirement for the caller's shelter. Its deadline is relative to the operational clock. |
| POST `/portal/shelter/requests/{demand_id}` | Shelter owner. Revise quantity and urgency against the demand version. Quantity must cover existing commitments. |
| POST `/portal/shelter/requests/{demand_id}/shortage` | Shelter owner. Record a shortage against the demand version. This is an advisory report. |
| POST `/portal/shelter/deliveries/{allocation_id}/receipt` | Shelter owner. Confirm actual quantity received against a completed delivery version. One confirmation per allocation. A lower observed quantity creates a shortage alert. |
| GET `/portal/volunteer` | Volunteer. Read own availability version, assigned routes, custody states, recovery instructions, and past plan snapshots. Pass `before_version` for older history. |
| POST `/portal/volunteer/available` | Volunteer. Return to availability against the current availability version once protected cargo has been handed off. |
| POST `/portal/volunteer/disruptions` | Volunteer. Queue unavailability or report a disruption on an active assigned allocation, with expected plan and availability versions. |
| GET `/portal/volunteer/operations/{operation_id}` | Owning volunteer. Read operation ID, status, and error code. The local-only POST `/portal/volunteer/operations/{operation_id}/run` executes the same durable job. |
| GET `/portal/oversight` | Coordinator. Inspect request fulfillment, route custody, recent collection and delivery audit, volunteer disruption jobs, shortage reports, and recovery alerts. |
| POST `/reservations` | Coordinator. Atomic P5 reservation. Requires demand and inventory versions for every line. |
| GET `/reservations/{batch_id}` | Coordinator or assigned volunteer. Read the live batch status and version. |
| POST `/reservations/{batch_id}/{action}` | `cancel` is for coordinators and manually reserved batches. `collect` and `deliver` permit coordinators or assigned volunteers. Use a reservation-release disruption to cancel a booked batch atomically with its replan. Collection on a disabled route is rejected. |
| POST `/disruptions` | Coordinator. Persist a typed P6 event for execution with an expected plan version. |
| GET `/operations/{operation_id}`, POST `/operations/{operation_id}/run` | Coordinator. Poll a persisted operation or let the current caller execute it under a bounded lease. |
| GET `/events`, `/audit` | Coordinator. P6 event/replan history and P5 inventory audit. |

The API uses 201 for creations and 202 for queued work. Job execution returns a typed operation record with `pending`, `running`, `succeeded`, `degraded`, `recovery_required`, `ignored_stale_event`, `deferred`, or `failed`. Inspect the status and any solver results after execution. Retrying a deferred donation after the missing stream version arrives can advance its operation.

Error bodies contain `code`, `message`, and `correlation_id`. The main error statuses are 401 for missing or invalid authentication, 403 for forbidden operations, 404 for absent or inaccessible resources, 409 for stale versions and conflicting writes, 413 for requests larger than 64 KiB, 422 for invalid input, and 503 for storage unavailability. Unknown server exceptions are sanitized. The API propagates valid correlation IDs up to 64 characters, issues new ones as needed, and logs request method and status in structured records. It omits authorization headers, payloads, and exception text from those records.

## Persistence and security

Local bearer authentication is off by default and rejected in cloud mode. A server-provided token map binds opaque ASCII credentials of at least 32 characters to roles and subjects. The application ignores client-supplied role headers. Cloud mode consumes API Gateway's verified Cognito authorizer context. The adapter checks the issuer, audience, access-token use, timestamps, scope and administrator-managed role-to-entity binding. Coordinator endpoints have explicit access checks. Restricted callers see only their own resources or assignments. CORS defaults to no cross-origin access. Cloud mode requires explicit HTTPS origins. The request boundary limits input and logs only sanitized request metadata. See [Security](SECURITY.md).

Job submissions store the request fingerprint, expected plan version, typed event, and public status in DynamoDB. A same-ID retry with the same payload returns the stored status. A changed payload gets 409. The runner claims an operation by conditional write and executes synchronously for the claimant. After a worker interruption, a later invocation can reclaim the five-minute lease. P6's durable event ID resolves whether the earlier attempt already published a plan, including when the worker failed to store its final status. Future Lambda and EventBridge integration can invoke the same application service. This phase uses an explicit runner call as its trigger.

The P8 cloud adapter dispatches accepted jobs asynchronously and omits the local runner route. Cloud clients poll the operation status endpoint. [AWS infrastructure](AWS.md)

The P10 map projection supplies the planning time, current plan version, and event-stream watermarks for the existing disruption contract. It returns HTTP 409 if the head changes during assembly. Delivered quantity comes from completed delivery records. Inventory and custody states reflect their latest ledger reads. The execution mode controls whether the frontend displays the local runner.

Portal ownership comes from the authenticated subject. Requests for another shelter's demand or delivery, another volunteer's assignment, or another volunteer's job return 404. Wrong roles receive 403. Volunteer jobs use the existing P6 worker with a durable owner field and return a scoped status projection to the volunteer. A pending job can become stale while awaiting execution. The coordinator can inspect the full result using the existing operation endpoint.

Shelter mutations commit the request and any planning-head changes together with a scoped idempotency receipt. New requirements become eligible input for future plans. Request updates preserve committed stock and advance the corresponding event watermarks. Shortage reports and receipt discrepancies remain advisory. The original physical ledger and completed delivery record are preserved. A receipt confirmation is independent of the volunteer's handoff and records the shelter's observed quantity once. Volunteers still use the P5 reservation transition endpoint for collection and delivery. The original custodian can confirm handoff of in-transit cargo during recovery. A paused route rejects new collection. Return to availability is blocked while the volunteer has in-transit cargo, and the command does not reactivate paused routes.

Reservations use P5 operation IDs and receipts. Collection and delivery add a plan head version check to the P5 commit so assignment changes cannot race past authorization. P6 commits replacement reservations, the active pointer, the plan, and the event audit together. DynamoDB enforces the transaction limits. Synthetic initialization uses a durable claim and publishes the ready marker once the fixture and plan head exist. Dedicate a table to one fixture and plan namespace. Offset pagination currently reads the matching repository records before slicing. Operational metrics are point-in-time reads of individual ledgers. They do not require the P5 process-local admission optimization for correctness.

## Reproduction and measured results

```powershell
.\.venv\Scripts\python.exe scripts/dev.py api-contract docs/openapi.json
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
$env:WINTERGRID_API_BENCHMARK = 'test-results/p7-api.json'
$base = Join-Path (Get-Location) ('test-results/p7-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q --basetemp $base
```

The Windows run used the ASGI HTTP test client and native boto3 against a fresh DynamoDB Local table. Timings include HTTP handling and database calls, with no network hop between the test client and FastAPI. The small synthetic seed-42 workflow initialized the scenario, published the first plan, created and cancelled a manual reservation, collected a booked batch, submitted a volunteer disruption, ran replanning, delivered the cargo, and reconciled inventory.

A separate loopback Uvicorn smoke check returned HTTP 200 from liveness and readiness against a freshly initialized DynamoDB Local table. Readiness reported `initialized: false` before loading a demo.

| Measured calls | Samples | Latency |
| --- | ---: | --- |
| Reads across routes, inventory, dashboard and metrics | 4 | Median 12.49 ms, range 10.02–15.19 ms |
| Reservation, cancellation, collection, disruption submission and delivery | 5 | Median 26.16 ms, range 14.14–34.07 ms |
| Initial plan execution | 1 | 1,052.73 ms, allocation OPTIMAL and routing FEASIBLE |
| Disruption execution | 1 | 107.18 ms, recovery required, allocation OPTIMAL and routing OPTIMAL for the eligible work |

Final reconciliation recorded 194 units received, 184 available, 0 reserved, 0 in transit, and 10 delivered. The disruption retained the original cargo custody while the route required recovery. The tests covered authentication, ownership, schema validation, oversized bodies, correlation, CORS, same-ID requests, stale versions, concurrent submissions, timeout, database failure, atomic rollback, and replay after a crash on either side of publication. All 219 Pytest cases passed in 49.43 seconds with zero skips, plus Ruff, pip check, Vitest 1/1, and the frontend production build. Three OR-Tools SWIG deprecation warnings were emitted. Raw timings are under the ignored `test-results/p7-api.json`.

## P12 provider inputs

Coordinator-only `GET /api/v1/providers` reads enabled flags, freshness timestamps, the weather snapshot and rule, and road matrix provenance. `POST /api/v1/providers/{kind}/refresh` accepts `weather` or `roads` and returns a typed outcome (`cached`, `refreshed`, `disabled`, `rate_limited`, `unavailable`, or `site_limit`). These operations do not publish plans or change inventory. Concurrent cache refreshes are guarded by a shared conditional permit.

Coordinator-only `GET` and `POST /api/v1/routes/{vehicle_id}/geometry?version={version}` read or request a road shape for the current published route. A stale version returns HTTP 409. The body distinguishes cached geometry, a cache miss, and unavailable geometry. The operations map includes declared and effective urgency, current provider cache status, and the published plan's weather and route cost basis. [Provider contracts and scope](PROVIDERS.md)

## P13 benchmark report

`GET /api/v1/benchmarks` is coordinator-only and returns a typed, static synthetic benchmark snapshot. It includes measured sample counts, median and extrema, and run and solver statuses by workload, disruption and method. The endpoint performs no optimization and can be read before a demo scenario is initialized. See the benchmark guide for raw data and provenance. [Benchmark methodology](BENCHMARKS.md)
