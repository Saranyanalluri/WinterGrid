# WinterGrid

**Every blanket. Where it matters most.**

![Synthetic data](https://img.shields.io/badge/data-synthetic-176B68)
![Backend — 271 tests passed](https://img.shields.io/badge/backend-271%20tests%20passed-217A46)
![Frontend — 40 tests passed](https://img.shields.io/badge/frontend-40%20tests%20passed-217A46)
![AWS deployment — pending approval](https://img.shields.io/badge/AWS%20deployment-pending%20approval-A66B13)

WinterGrid is an event-driven system for planning winter relief deliveries across a **synthetic Delhi-area scenario**. It allocates stock by urgency and fairness, routes vehicles around capacity and deadlines, and adjusts the plan when a volunteer or road becomes unavailable. A shared ledger records which supplies are available, reserved, in transit, or delivered.

[Demo video](#demo-video) · [Quick start](#quick-start-one-command-demo) · [Run locally](#run-locally) · [Try the demo](#try-the-demo) · [See the benchmarks](#benchmarks) · [Pre-deploy checklist](docs/PRE_DEPLOY_CHECKLIST.md) · [Read the AWS pilot runbook](docs/P15_DEPLOYMENT.md)

## Demo video

[![WinterGrid demo: plan, disruption and automatic re-plan](docs/media/wintergrid-demo.gif)](docs/media/wintergrid-demo.mp4)

A narrated 3-minute video on synthetic data covering the problem, the live workflow (urgency-first planning, operations map, volunteer cancellation, automatic re-plan, audit trail), the tech stack, the AWS serverless architecture, results and lessons. [Watch the video (MP4)](docs/media/wintergrid-demo.mp4) · [Transcript](docs/VIDEO_TRANSCRIPT.md).

## Quick start: one-command demo

Want to see it in under five minutes? The demo needs only **Python 3.11** and **Node.js 22.12+, 24 or 26**. Docker, DynamoDB Local, cloud credentials and hand-made tokens are not needed.

| Step | Windows PowerShell | Linux / macOS |
| --- | --- | --- |
| 1. Install pinned dependencies (once) | `py -3.11 scripts/dev.py setup --optimization` | `python3.11 scripts/dev.py setup --optimization` |
| 2. Launch API, seed data and UI | `py -3.11 scripts/dev.py demo` | `python3.11 scripts/dev.py demo` |

The launcher starts the API on an **in-memory store** that keeps the same atomic, version-checked commit contract as DynamoDB. It seeds the synthetic seed-42 scenario, creates fresh per-run tokens and opens the app at `http://127.0.0.1:5173`. Choose **Sign in** and pick a **demo persona**: the coordinator, a shelter or a volunteer. Then follow [Try the demo](#try-the-demo). Data resets when you press Ctrl+C. Use `--preset medium` or `--preset large` for bigger scenarios.

> The in-memory mode and persona buttons are local only. The API refuses in-memory storage outside local mode, and production frontend builds drop the persona list. Benchmarks and contention results in this README were measured against DynamoDB Local, so use the full setup below to reproduce them.

## The problem

A shelter may need blankets tonight while the nearest warehouse has already promised its stock elsewhere. A route can become unusable after a volunteer cancels or a road closes. Under time pressure, coordinators need to know which requests are still uncovered, which work can move to another crew, and who is responsible for supplies already collected. A second reservation or an unsafe reassignment can turn a workable response into a shortage.

WinterGrid ties planning, custody and recovery together. It gives coordinators a plan they can inspect before dispatch and keeps inventory authoritative when the plan changes.

| Design choice | Why it matters |
| --- | --- |
| Urgency and fairness before distance | Scarce stock goes where it can cover the most urgent demand. Comparable requests can share coverage before proximity decides where to source it. |
| Independent validation of every proposal | Routes are checked against pickup order, vehicle capacity, time windows and quantity conservation. Unassigned units and solver limits remain visible. |
| Atomic reservations and plan publication | A plan and its reservations commit together. A failed transaction cannot leave partial bookings behind. |
| Custody-aware replanning | Uncollected work can move to another crew. Collected stock stays with its recorded custodian until a verified handoff. Completed deliveries remain in the record. |
| Repeatable offline evaluation | Reviewers can run the same synthetic inputs and baseline comparisons with DynamoDB Local and without cloud credentials. |

## Implemented features

| Area | What works |
| --- | --- |
| Data and domain | Typed, versioned aggregates and events. Seeded scenario generation, import/export validation, explicit units and provenance, and practical shortage and disruption fixtures. |
| Planning and dispatch | Multi-center, multi-resource integer allocation and capacity-constrained pickup and delivery. FIFO, nearest-first and urgency-first baselines. Explicit unassigned quantities, solver proof status, independent validation and stable reason codes. |
| Replanning | Versioned plan history, event deduplication, targeted replanning, comparisons, protected commitments, recovery alerts and audit history. |
| Inventory | Atomic multi-resource reservations, cancellation and explicit expiration, collection and delivery, durable idempotency, and per-ledger reconciliation. |
| Coordinator interface | Command Center, Operations Map, Inventory, Shelters, Volunteers, Delivery Plans, Disruption Center, Audit History, Analytics and Portal Oversight. Map overlays stay available when background tiles are hidden or unavailable. |
| Shelter and volunteer portals | Scoped demand edits, shortage reports and receipt history. Volunteer availability, ordered stops, collection, handoff and protected recovery instructions. |
| API and infrastructure | FastAPI under `/api/v1`, generated TypeScript contract, role and entity authorization, request limits, pagination, structured logs, and durable operation polling. SAM defines asynchronous AWS execution and recovery. |
| Optional providers and evaluation | Cached Open-Meteo and OSRM integrations, provenance and freshness labels, offline Haversine estimates, checked-in benchmarks and API-backed Analytics. |

### Roles and workflows

| Role | Workflow |
| --- | --- |
| **Coordinator** | Review stock and unallocated demand, choose requests, submit an initial plan, and inspect allocation quantities, route stops and solver status. After a disruption, compare plan versions and follow the recovery alert. |
| **Shelter** | Submit or revise requirements and urgency, report shortages, track deliveries and confirm the quantity received. Receipt discrepancies remain visible as observations separate from inventory. |
| **Volunteer** | Manage availability, locate collection and delivery stops, confirm collection and report disruptions. Follow recovery instructions for cargo already collected, confirm delivery after handoff, and return to available. |

The UI distinguishes **unallocated**, **allocated but undelivered**, and **delivered** quantities. Planned arrival and custody confirmation use the scenario clock. Shelter receipt uses the server's recording time. Map markers show planned crew departure sites. WinterGrid does not collect GPS positions. [Frontend guide](docs/FRONTEND.md) · [API endpoints](docs/API.md#endpoints)

## Architecture

One Python backend serves local HTTP and the proposed AWS deployment. Both paths use the same application services. Local jobs run through **Run or resume locally**. The AWS design returns a persisted operation ID and dispatches the solver asynchronously.

```mermaid
flowchart LR
    UI["React workspaces"]
    subgraph Local["Local development"]
        Vite["Vite proxy"] --> LocalAPI["FastAPI and local job runner"]
        LocalAPI <--> LocalDB[("DynamoDB Local")]
    end
    subgraph Pilot["AWS SAM design · deployment pending"]
        Cognito["Cognito user pool"] -->|"JWT issuer"| Gateway["API Gateway HTTP API"]
        Gateway --> API["FastAPI Lambda"]
        API -->|"Persist job"| DB[("DynamoDB and due-operation index")]
        API -->|"Dispatch operation ID"| Bus["EventBridge"]
        Bus --> Worker["Solver worker Lambda"]
        Worker <--> DB
        DB -->|"Due jobs"| Recovery["Scheduled recovery Lambda"]
        Recovery --> Bus
        Bus --> Queue["SQS failure queue"]
        Worker --> Queue
        Queue --> Monitor["CloudWatch and SNS"]
        Worker --> Monitor
    end
    UI --> Vite
    UI --> Gateway
```

| Technology or AWS service | Responsibility |
| --- | --- |
| Python **3.11**, Pydantic **2.12.5**, FastAPI **0.168.2**, Uvicorn, boto3 | Typed domain, HTTP API, application rules and DynamoDB access. |
| OR-Tools **9.15.6755**, NumPy, pandas, protobuf | CP-SAT allocation and RoutingModel search with pinned native dependencies. |
| React **19.2.8**, TypeScript **5.9.3**, Vite **8.4.4**, Tailwind CSS **4.3.3** | Responsive workspaces, generated OpenAPI types and the production frontend build. |
| Leaflet **1.9.4**, OpenStreetMap, Open-Meteo, OSRM | Bundled map controls and overlays, optional attributed basemap tiles, weather estimates and estimated road-network costs and shapes. |
| DynamoDB Local **2.6.1** and AWS DynamoDB | Local integration and cloud persistence for transactions, plan and audit history, idempotency receipts and the operation recovery index. |
| AWS SAM, Docker, Amazon ECR | Defines infrastructure, builds the Linux amd64 Debian Bookworm container, and provides the planned digest-pinned image registry. |
| API Gateway and Amazon Cognito | HTTP routing, throttling, CORS and signed access-token validation. Administrators bind user roles through Cognito groups. |
| AWS Lambda, Amazon EventBridge and Amazon SQS | API, solver and recovery execution, async dispatch and scheduled retries, and a failure queue. |
| CloudWatch, SNS and AWS Budgets | Logs, metrics, alarms, operator notifications and proposed spending alerts. |
| AWS Amplify Hosting | Proposed password-protected static frontend hosting, configured with the public API origin. |
| Pytest, Ruff, Vitest, GitHub Actions, Trivy | Test suites, lint, the Windows/Linux CI definition and container scans. Broader Playwright workflows are scheduled for P16. |

[Architecture notes](docs/ARCHITECTURE.md) · [SAM template](infra/template.json) · [Frontend dependency pins](frontend/package.json)

### Allocation and routing

**Allocation.** CP-SAT chooses integer quantities for each compatible center and request. Available stock and unallocated demand cap the solution. Four stages minimize urgency-weighted unmet units, maximize fairness, minimize allocation distance, and minimize canonical arc-rank cost. Low, normal, high and critical urgency have weights **1, 2, 4 and 8**. Fairness maximizes the sum of minimum per-request coverage across comparable urgency-and-resource groups. Each stage is fixed for the next only after solver proof. An incomplete solve can return a validated incumbent with an explicit status. Allocation distance is **quantity × center-to-shelter metres**, a sourcing cost. [Allocation formulation](docs/OPTIMIZATION.md#model)

**Routing.** RoutingModel turns allocations into indivisible pickup-and-delivery lots. It enforces pickup before drop-off on the same vehicle, capacity in grams, volunteer availability, hard delivery windows and shift length. Its bounded integer objective prioritizes urgency-weighted undelivered units, then route distance, then vehicles used. Independent route replay checks the result. Route distance includes return to depot and is measured separately from allocation distance. A feasible route can be useful without a global optimality proof. [Routing objectives and statuses](docs/ROUTING.md#objective-and-statuses)

### Disruptions and inventory

Versioned events cover volunteer withdrawal, stock changes, new or revised demand, urgency updates, directed road closures and reopenings, and reservation releases. The planner verifies event and plan versions, deduplicates replays, and replans only the eligible scope. It favors urgency coverage and limits reassignment. Collected or completed work is frozen. If a route becomes unsafe, the plan flags recovery and records who holds the cargo.

```mermaid
flowchart TD
    Event["Versioned disruption"] --> Check["Deduplicate and check plan and event versions"]
    Check --> Scope["Freeze protected bookings and select affected work"]
    Scope --> Solve["Allocate, route and validate a replacement"]
    Solve --> Fit{"Valid and within transaction limits?"}
    Fit -->|Yes| Publish["Commit reservations, audit, plan and event receipt together"]
    Fit -->|No| Retain["Retain the prior plan and flag degraded or recovery status when needed"]
```

Stock moves **available → reserved → in transit → delivered**. Cancellation and expiration can return reserved stock to available exactly once. Collection and expiration compete on the stored version. Each ledger enforces `available + reserved + in_transit + delivered = received_quantity`. Donations increase available and received by the same amount. Durable operation IDs and payload fingerprints protect retries across restarts. [Inventory lifecycle](docs/INVENTORY.md) · [Replanning mechanics](docs/REPLANNING.md)

## Synthetic data and geography

The [seed-42 demo](datasets/demo-small.json) uses fictional shelters, collection centers and volunteers with blanket and winter-kit requests. Coordinates come from a simplified Delhi-area envelope and timestamps from a fixed December 2026 scenario clock. The same generator version, preset, seed and configuration reproduce the fixture. Small, medium and large presets cover **10 / 50 / 200 shelters**, **2 / 5 / 20 centers**, and **5 / 15 / 50 volunteers**. Additional presets cover shortages, withdrawal, increased demand, insufficient transport, reservation conflicts, satisfiable demand and an isolated shelter.

Offline travel uses Haversine distance and estimated durations. Optional public provider calls are allowlisted, validated, rate-limited and cached in DynamoDB. Fresh weather can adjust planning urgency. Fresh OSRM matrices can supply road costs, and the map can show attributed road shapes. These are estimates around synthetic locations. Fixture responses exercised caching and planning. Live provider probes were blocked in the verification environment. [Dataset design](docs/DATASETS.md) · [Providers and attribution](docs/PROVIDERS.md)

## Benchmarks

The frozen P13 run contains **134 attempts** across seeds **42 and 91**. It includes 56 end-to-end comparisons, 24 transport diagnostics and 54 disruption runs. It ran on one Windows host with an Intel Core i5-13420H, Python 3.11.9 and OR-Tools 9.15.6755. Paired methods received identical inputs. CP-SAT used one worker and five seconds. Routing used 1.5 seconds, an eight-hour shift and 60 seconds of service per stop. Distances used offline Haversine calculations and durations assumed 25 km/h. Independent validation found **zero observed capacity or deadline violations** in the validated outputs. The artifacts retain timeouts, missing solutions and retained plans. [Frozen protocol](backend/wintergrid/benchmarking/protocol.json) · [Methodology and results](docs/BENCHMARKS.md)

### Allocation and routing comparisons

FIFO favors older requests, nearest-first favors shorter eligible allocations and nearer pickups, and urgency-first prioritizes higher urgency. WinterGrid runs CP-SAT and RoutingModel. Each cell shows **median urgency-weighted unmet units / median vehicle-route km** across the two seeds. Distance is rounded to one decimal.

| Workload | FIFO | Nearest-first | Urgency-first | WinterGrid |
| --- | ---: | ---: | ---: | ---: |
| Small | 0 / 257.7 | 0 / 250.1 | 0 / 254.2 | 0 / 46.6 |
| Medium | 0 / 1,310.0 | 0 / 757.5 | 0 / 1,436.2 | 0 / 628.3 |
| Large | 0 / 4,919.1 | 0 / 1,445.5 | 0 / 4,779.7 | 0 / 3,202.0 |
| Resource scarcity | 571 / 51.7 | 543 / 21.2 | 491 / 51.2 | 491 / 25.0 |
| Transport scarcity | 456 / 914.7 | 356 / 866.3 | 402 / 899.6 | 355 / 877.3 |
| Critical demand | 40 / 249.4 | 36 / 225.6 | 40 / 249.4 | 0 / 47.9 |
| Mixed capacity | 282 / 735.3 | 132 / 726.1 | 157 / 733.0 | 94 / 679.5 |

WinterGrid covered **all 10 critical shelters** on both critical-demand seeds. Under resource scarcity, it matched urgency-first's median weighted unmet demand and achieved **1,913 vs. 1,250 basis points** on the benchmark fairness metric. Urgency-first fully covered more critical shelters on seed 91 in that case. For large workloads, all methods covered every request and nearest-first drove less than half of WinterGrid's estimated distance. On transport-scarcity seed 91, nearest-first covered **97 units** and WinterGrid covered **94**.

WinterGrid's median end-to-end latency was **1.868 s small**, **1.869 s medium**, and **6.671 s large**. The large allocations proved zero weighted unmet demand before reaching `UNKNOWN` in the fairness stage. Both validated incumbents led to feasible routes. None of the 14 WinterGrid end-to-end routes had a global routing optimality proof. The results describe two seeds on one host.

### Disruption comparisons

Each strategy received a cloned DynamoDB Local state and an identical volunteer withdrawal, directed road closure or demand increase. Each cell shows **median wall time / median weighted unmet units**, based on six runs per workload and strategy.

| Workload | Static | Full recomputation | Incremental |
| --- | ---: | ---: | ---: |
| Small | 0.037 s / 485 | 1.813 s / 485 | 0.814 s / 465 |
| Medium | 0.068 s / 2,774 | 3.080 s / 2,774 | 1.636 s / 2,766 |
| Large | 0.149 s / 11,030 | 11.683 s / 11,030 | 1.775 s / 11,008.5 |

Full recomputation exceeded the **100-action atomic transaction limit** in all 18 cases and retained the prior plan. Incremental published in **18/18**, with six to 22 actions and median assignment churn of 4.5 units. All 54 persisted states preserved both protected bookings and reconciled inventory. Static was faster because it applied the disruption without searching for a replacement.

[Raw JSON](docs/benchmarks/raw.json) · [Raw CSV](docs/benchmarks/raw.csv) · [Machine-readable report](backend/wintergrid/benchmarking/released.json) · [Planning chart](docs/benchmarks/planning.svg) · [Disruption chart](docs/benchmarks/disruptions.svg) · [Transport chart](docs/benchmarks/transport.svg)

### Verification snapshot

| Check | Recorded result |
| --- | --- |
| Application regression | **271 backend tests**, zero skips against DynamoDB Local. **36 frontend tests** with an inherited API URL deliberately set. Ruff, `pip check`, TypeScript, OpenAPI consistency and production build passed. |
| Manual browser workflow | Initial-plan retry and basemap fallback passed. The volunteer collected **10 blankets**, retained custody through plan **2 → 3**, completed delivery and returned to available. The shelter recorded receipt. Final inventory was **184 available, 0 reserved, 0 in transit, 10 delivered, 194 received**. |
| Independent contention | **128 requests** across eight processes, with **122 overlapping**. **37 accepted**, **91 stock/demand rejections**, **217 conflicts retried** and **17.09 requests/s**. p50/p95/p99 were **5.90 / 6.73 / 6.98 s**. Inventory reconciled with no duplicate reservations, negative stock or partial writes. |
| Linux release | SAM BuildKit build, native solver smoke and candidate `pip check` passed. **20 integration tests passed in 8.91 s**. |

[Project state](docs/STATE.md) · [Reliability measurements](docs/RELIABILITY.md) · [Release evidence](docs/SECURITY.md#p14-final-predeployment-evidence)

## Run locally

Use **Python 3.11**, Git and Node.js **26.x**, **24.x**, or **22.12+ within 22.x** with npm. CI uses Node 26. The Linux seeding example also uses curl. Run Docker Desktop or Docker Engine with Compose v2 for DynamoDB Local. The emulator binds to loopback, uses dummy credentials and stores data in memory. Initial setup needs access to dependency registries or the documented [offline cache](docs/SECURITY.md#manual-powershell-remediation).

Run from the repository root. The API, frontend and database use ports **8080**, **5173** and **8000**. Use separate terminals for the API and frontend.

### 1. Install dependencies and start the database

| Task | Windows PowerShell | Linux |
| --- | --- | --- |
| Create the environment and install pins | `py -3.11 scripts/dev.py setup --optimization --inventory` | `python3.11 scripts/dev.py setup --optimization --inventory` |
| Validate and start Compose | `docker compose config --quiet`, then `docker compose up -d dynamodb` | Same |
| Probe DynamoDB Local | `.\.venv\Scripts\python.exe scripts/dev.py inventory probe` | `.venv/bin/python scripts/dev.py inventory probe` |

Setup creates `.venv` and runs `npm ci`. Retry the probe if the emulator is still starting. If the Windows launcher cannot find 3.11, invoke the installed Python 3.11 executable for setup. No cloud credentials are needed.

### 2. Configure demo identities and start the API

Generate local-only tokens for the coordinator, shelter 001 and all five fixture volunteers. Keep them in your local terminal session.

**Windows PowerShell**

```powershell
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_ENDPOINT = 'http://127.0.0.1:8000'
$env:WINTERGRID_DYNAMODB_TABLE = 'wintergrid-demo-' + [guid]::NewGuid().ToString('N')
$env:WINTERGRID_CORS_ORIGINS = 'http://127.0.0.1:5173'
$env:WINTERGRID_DEMO_AUTH = '1'
$env:WINTERGRID_OPEN_METEO = '0'
$env:WINTERGRID_OSRM_DEMO = '0'
$identities = @(@{role='coordinator';subject='local-coordinator'}, @{role='shelter';subject='shelter-001'})
$identities += @(1..5 | ForEach-Object { @{role='volunteer';subject=('volunteer-{0:D3}' -f $_)} })
$tokens = @{}
foreach ($identity in $identities) { $tokens[[guid]::NewGuid().ToString('N')] = $identity }
$env:WINTERGRID_DEMO_TOKENS = $tokens | ConvertTo-Json -Compress
$tokens.GetEnumerator() | ForEach-Object { "$($_.Value.subject) $($_.Key)" }
.\.venv\Scripts\python.exe scripts/dev.py inventory init
if ($LASTEXITCODE) { throw 'DynamoDB Local table initialization failed' }
.\.venv\Scripts\python.exe scripts/dev.py api
```

**Linux (Bash)**

```bash
export WINTERGRID_DATABASE_MODE=local WINTERGRID_DYNAMODB_ENDPOINT=http://127.0.0.1:8000
export WINTERGRID_DYNAMODB_TABLE="wintergrid-demo-$(.venv/bin/python -c 'import uuid; print(uuid.uuid4().hex)')"
export WINTERGRID_CORS_ORIGINS=http://127.0.0.1:5173 WINTERGRID_DEMO_AUTH=1
export WINTERGRID_OPEN_METEO=0 WINTERGRID_OSRM_DEMO=0
WINTERGRID_DEMO_TOKENS="$(.venv/bin/python - <<'PY'
import json
from uuid import uuid4

identities = [("coordinator", "local-coordinator"), ("shelter", "shelter-001")]
identities.extend(("volunteer", f"volunteer-{i:03d}") for i in range(1, 6))
print(json.dumps({uuid4().hex: {"role": role, "subject": subject} for role, subject in identities}))
PY
)"
export WINTERGRID_DEMO_TOKENS
.venv/bin/python -c 'import json, os; [print(v["subject"], k) for k, v in json.loads(os.environ["WINTERGRID_DEMO_TOKENS"]).items()]'
.venv/bin/python scripts/dev.py inventory init && .venv/bin/python scripts/dev.py api
```

### 3. Seed the fixture and start the frontend

In a second terminal, enter the coordinator token printed by the API setup. Leave `VITE_API_BASE_URL` blank in any local frontend configuration so Vite uses its loopback proxy.

**Windows PowerShell**

```powershell
$token = Read-Host 'Local coordinator token'
Invoke-RestMethod 'http://127.0.0.1:8080/api/v1/demo' -Method Post -ContentType 'application/json' -Headers @{ Authorization = "Bearer $token" } -Body '{"operation_id":"seed-demo","preset":"small","seed":42}'
Remove-Item Env:VITE_API_BASE_URL -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe scripts/dev.py web
```

**Linux (Bash)**

```bash
read -r -s -p 'Local coordinator token: ' token
printf '\n'
curl --fail-with-body -X POST http://127.0.0.1:8080/api/v1/demo \
  -H "Authorization: Bearer $token" -H 'Content-Type: application/json' \
  --data '{"operation_id":"seed-demo","preset":"small","seed":42}'
unset VITE_API_BASE_URL
.venv/bin/python scripts/dev.py web
```

Open [the local frontend](http://127.0.0.1:5173) and choose **Sign in**. Paste the coordinator token and choose the **Coordinator** workspace. [Local API docs](http://127.0.0.1:8080/docs) are available while the API runs. Stop the API and frontend with Ctrl+C. `docker compose down` stops the emulator and clears its in-memory data.

### Try the demo

With `scripts/dev.py demo`, each sign-in below is a click on the matching **demo persona**. Use a separate browser tab for each role, because sessions are kept per tab.

1. In **Delivery Plans**, select only **Shelter 001 · Blanket**. **Critical and high** and **All by urgency** select larger batches in one click. Review and confirm the submission, then choose **Run or resume locally**. Inspect the route, assigned volunteer and reservation in **Operations Map**.
2. In another tab, use the token for that volunteer's ID. Confirm collection, report a disruption and run the operation from the volunteer tracker.
3. As coordinator, inspect the revised plan and the protected booking in the recovery alert. As the volunteer, confirm handoff and return to available.
4. Sign in as `shelter-001` and record receipt. As coordinator, inspect the inventory totals and audit history. The [manual browser guide](docs/FRONTEND.md#p14-browser-verification) has additional map and keyboard checks.

## Test and reproduce

DynamoDB Local must be running for a zero-skip backend run. Use the loopback endpoint in the test terminal. If you change the Compose port, export `WINTERGRID_DATABASE_MODE=local` and `WINTERGRID_DYNAMODB_ENDPOINT` with the matching port.

| Task | Windows PowerShell | Linux (Bash) |
| --- | --- | --- |
| Enable DynamoDB integration | `$env:WINTERGRID_RUN_DYNAMODB_TESTS='1'` | `export WINTERGRID_RUN_DYNAMODB_TESTS=1` |
| Full backend suite with a fresh temp directory | `.\.venv\Scripts\python.exe -m pytest -q --basetemp ("test-results/pytest-" + [guid]::NewGuid().ToString('N'))` | `mkdir -p test-results`, then `.venv/bin/python -m pytest -q --basetemp "$(mktemp -d test-results/pytest.XXXXXX)"` |
| Lint and dependency check | `.\.venv\Scripts\python.exe -m ruff check .` and `.\.venv\Scripts\python.exe -m pip check` | `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pip check` |
| Frontend tests and production build | `npm.cmd --prefix frontend test` and `npm.cmd --prefix frontend run build` | `npm --prefix frontend test` and `npm --prefix frontend run build` |

The production build checks TypeScript and OpenAPI consistency, then writes `frontend/dist`. The next commands use Linux paths. In PowerShell substitute `.\.venv\Scripts\python.exe` for `.venv/bin/python`. The last two commands create temporary tables against DynamoDB Local.

```bash
.venv/bin/python scripts/dev.py scenario validate datasets/demo-small.json
.venv/bin/python scripts/dev.py allocation compare datasets/demo-small.json --seed 42 --time-limit 3
.venv/bin/python scripts/dev.py routing compare datasets/demo-small.json
.venv/bin/python scripts/dev.py benchmarking --output test-results/p13
.venv/bin/python scripts/dev.py inventory benchmark --requests 128 --processes 8 --stock 37
```

The comparative runner writes its protocol, host details, raw results, summary and charts to the output directory. Timings and outcomes under a solver time limit can vary by host. [Testing guide](docs/TESTING.md) · [Benchmark reproduction](docs/BENCHMARKS.md#reproduce)

## Security, reliability and deployment

API Gateway verifies signed Cognito access tokens in the cloud design. The backend rechecks issuer, audience, required scope and entity ownership. Administrator-managed groups map identities to one role. Demo auth is local only. The SAM template defines scoped IAM, explicit CORS and throttling, encrypted storage, structured logs, and a worker with no public endpoint.

A job is persisted before dispatch. Conditional leases and the due-operation index make missed or interrupted work eligible for recovery. Replay returns durable receipts, and atomic transactions reject partial or oversized publication. These checks ran with DynamoDB Local and fixture AWS events. [Security](docs/SECURITY.md) · [Worker recovery and contention](docs/RELIABILITY.md)

**P14 local release verification is complete. P15 deployment awaits approval.** The final runtime and SAM candidate scans match on **382 findings**, including **2 critical, 76 high and 3 with listed fixes**. The three fix-listed rows come from pip's embedded setuptools SBOM. The affected paths are outside its vendored subset. One critical finding concerns MiniZip, which Debian Bookworm zlib does not build. The other concerns SQLite, which is present in the image. The application exposes no SQL interface. The manual Python and npm audits reported zero known vulnerabilities in their dependency scope. All container findings remain visible. Broader desktop and mobile visual and keyboard checks, confirmation of the final UI labels, and hosted security and recovery checks remain pending. [Final scan evidence](docs/SECURITY.md#p14-final-predeployment-evidence)

The [P15 deployment runbook](docs/P15_DEPLOYMENT.md) covers temporary AWS credentials, budget alerts, Cognito roles, digest-pinned ECR publication, CloudFormation review, protected Amplify hosting, synthetic smoke tests and teardown. The [local Lambda release checks](docs/AWS.md#final-local-lambda-release-checks) build with BuildKit, test on Linux and scan both image candidates. The pilot is scoped to invited users and synthetic data.

### Projected AWS operating costs

The documented pilot estimate is **about USD 2.89/month** in US East (N. Virginia), before eligible allowances and tax. It is based on the following workload, with no measured AWS bill.

| Component | Estimated monthly cost | Assumptions |
| --- | ---: | --- |
| Backend stack | $2.24 | 10,000 API requests, 100 optimization jobs, 43,200 recovery ticks, about one million DynamoDB read units and 100,000 write units, plus storage, alarms and logs. |
| Amplify Hosting | $0.35 | 20 standard build minutes, 0.1 GB stored and 1 GB served. |
| Cognito allowance in the estimate | $0.30 | 20 direct Essentials users at $0.015 per billable user. The runbook proposes Lite for the pilot. The selected tier and account allowances affect the bill. |

API egress, SMS/email, domains and optional services can add cost. The proposed **USD 5 AWS Budget** is an alert threshold. [Cost model and pricing sources](docs/AWS.md#p15-deployment-checklist-and-pilot-estimate)

## Scale, applications and roadmap

The **200-shelter** workload exercises larger allocation, routing and disruption cases on one host. It establishes a benchmark point. Incremental replanning keeps transactions small, and the AWS design bounds worker concurrency. The 100-action transaction cap, per-item limits and fixed routing lots constrain wider planning. The transport diagnostics show that splitting every lot into single units can increase the stop count and reduce coverage under the same search budget.

The workflow could also support heat relief kits or other time-sensitive deliveries with scarce stock and a physical custody trail. Using it operationally would require approved site and demand data, verified travel and deadlines, privacy safeguards and a procedure for resolving discrepancies.

| Stage | Status |
| --- | --- |
| **P0–P14** | Domain and fixtures, planners, inventory, replanning, API, SAM template, frontend workflows, providers, benchmarks and local security verification implemented. |
| **P15** | Approval-gated synthetic AWS pilot. Verify hosted identity, dispatch, alarms, rollback, recovery and end-to-end inventory. |
| **P16** | Broader automated workflows and handoff, including Playwright scenarios and further assignment and delivery retry verification. |

[Detailed roadmap](docs/ROADMAP.md) · [Benchmark limits](docs/BENCHMARKS.md#limits)

## Repository structure

```text
backend/
  wintergrid/
    domain/         Typed entities, events and transitions
    scenarios/      Seeded fixtures and travel matrices
    allocation/     CP-SAT, baselines and validation
    routing/        RoutingModel, baselines and route replay
    inventory/      Reservation transactions and audits
    replanning/     Event processing and plan publication
    api/            FastAPI contracts, projections and application services
    cloud/          Lambda handlers, identity adapter and dispatch
    providers/      Optional road and weather adapters and cache policy
    benchmarking/  Runner, frozen protocol and released metrics
  tests/            Backend regression and integration tests
frontend/           React workspaces, tests, assets and typed API client
datasets/           Seeded demo scenario
docs/               Design notes, runbooks and benchmark artifacts
infra/              SAM template, Dockerfile and Lambda requirements
scripts/            Cross-platform setup, verification and release commands
.github/workflows/  Windows and Linux CI definition
```

## Documentation index

| Topic | Read |
| --- | --- |
| Project status and scope | [State](docs/STATE.md), [requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md), [development log](DEVELOPMENT_LOG.md) |
| Architecture and API | [Architecture](docs/ARCHITECTURE.md), [domain](docs/DOMAIN.md), [decisions](docs/DECISIONS.md), [REST API](docs/API.md), [OpenAPI contract](docs/openapi.json) |
| Data, optimization and custody | [Datasets](docs/DATASETS.md), [allocation](docs/OPTIMIZATION.md), [routing](docs/ROUTING.md), [inventory](docs/INVENTORY.md), [replanning](docs/REPLANNING.md) |
| Frontend and evaluation | [Frontend](docs/FRONTEND.md), [providers](docs/PROVIDERS.md), [benchmarks](docs/BENCHMARKS.md), [testing](docs/TESTING.md) |
| Security and rollout | [Security](docs/SECURITY.md), [reliability](docs/RELIABILITY.md), [AWS](docs/AWS.md), [pre-deploy checklist](docs/PRE_DEPLOY_CHECKLIST.md), [demo script](docs/DEMO_SCRIPT.md), [P15 runbook](docs/P15_DEPLOYMENT.md) |

## Contributing

Read [AGENTS.md](AGENTS.md) and check the [current phase](docs/STATE.md) first. Keep business rules in the existing backend and use the shared development launcher on Windows and Linux. Add regression coverage for changes to solver, custody, authorization or event behavior. If the API changes, run `.venv/bin/python scripts/dev.py api-contract docs/openapi.json` and `npm --prefix frontend run api:generate`. Use `.\.venv\Scripts\python.exe` and `npm.cmd` in PowerShell.

Keep credentials, local overrides, generated test artifacts and sensitive operational records out of Git. Label synthetic fixtures and document benchmark inputs and measured results. Deployment and remote pushes require separate authorization.
