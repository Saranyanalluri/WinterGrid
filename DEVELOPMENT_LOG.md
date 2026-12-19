# Development log

## December 17, 2026 · P0

- Initialized an empty Git repository on `main`. Added the Python health endpoint, React status page, cross-platform launcher, DynamoDB Local Compose service, CI matrix, smoke tests, and P0–P16 planning documents.
- Located Python 3.11.9 outside the launcher registry. The default Python was 3.12.10. Verified with Python 3.11.9, Node.js 26.15.0, npm 11.6.2, and Docker Compose 5.8.1 on Windows.
- Direct PyPI and npm registry requests failed. Setup succeeded with a wheelhouse from the local pip cache and `npm ci` from the local npm cache. Reused a matching resolution of public npm packages for the lockfile and verified a clean offline install. The Linux x64 native entries for Rolldown, Tailwind Oxide, and Lightning CSS are present in the lockfile.
- Fixed an offline wheel filename for Colorama and a Ruff line-length failure. Reran `scripts/dev.py check` successfully. Pytest ran one passing test, Vitest ran one passing test, the TypeScript/Vite build completed, Ruff passed, and `pip check` reported no broken requirements.
- Started both local processes for an HTTP check. The Vite landing page loaded and its proxied API health request returned the expected JSON with HTTP 200.
- Compose config validated successfully. Starting DynamoDB Local failed because the Docker engine pipe was absent. No loopback listener was present on port 8000, and the probe reported AWS CLI v2 missing. The standalone download was also unreachable, and the Java on PATH was version 8. DynamoDB Local runtime verification remains pending.
- Hosted CI and Linux execution were unverified. P0 stopped here with [P1–P16](docs/ROADMAP.md) pending.

## December 17, 2026 · P1

- Read the P0 project records and reviewed 31 P0 files for common secret signatures, binary or generated files, and unexpected package registries. The review found none. Verified that Git ignores local dependency caches, build output, and `.env`.
- Inspected the Git configuration and hook directory. There was no configured hook path and the directory contained only inactive sample hooks. The Docker Desktop status command emitted a logging-hook permission error and could not report a running engine. The requested Git hook failure could not be reproduced.
- Reran P0 before editing. Pytest 1/1, Vitest 1/1, production build, Ruff, and pip check passed. The P0 staging command failed with permission denied creating `.git/index.lock`. The workspace protects `.git`, which also blocks the requested P1 commit. Both phases remain in the working tree, and hook configuration was left intact.
- Added versioned Pydantic domain snapshots, quantity and capacity checks, lifecycle commands, reservation stock accounting, and six event contracts. The [domain reference](docs/DOMAIN.md) records transition graphs, units, version scope, and event behavior.
- Ran the full Windows regression after implementation. Pytest 72/72, Vitest 1/1, TypeScript and Vite production build, Ruff, and pip check passed. Ruff formatting passed for the eight new Python files.
- Used installed Python 3.11.9 and Node.js 26.15.0. Node.js 24 was unavailable through the accessible installations and cache. The Node.js download host was unreachable and the installed `fnm` executable failed to run.
- Compose configuration passed. DynamoDB Local runtime remained unavailable because the Docker engine pipe was missing and AWS CLI v2 was absent. Linux and hosted CI remain unverified. P2 has not started.

## December 17, 2026 · P2

- Added ten seeded synthetic presets using P1 models, UTC demand deadlines and future events, configurable resources and scarcity, and offline Haversine travel matrices with explicitly estimated durations.
- Added versioned JSON import and export, a generate/validate CLI, and the [seed-42 demo and dataset guide](docs/DATASETS.md). Added validation for references, timeline, matrix consistency, and named preset conditions.
- Verified the demo regenerates byte for byte and that the CLI rejects malformed JSON datasets. Generated 50 preset and seed combinations during a supplemental smoke run.
- Ran the full regression on Windows with Python 3.11.9 and Node.js 26.15.0. Pytest 111/111, Vitest 1/1, Ruff, pip check, and the TypeScript/Vite build passed.
- Observed local commit `959bfe3` appear during P2 with P0, P1, and initial P2 files. An unrelated untracked root file also appeared and was preserved. The session's read-only Git metadata prevented a P2 commit attempt. No remotes are configured.
- DynamoDB Local connectivity, Linux execution, and hosted CI remain unverified. P3 has not started.

## December 17, 2026 · P3

- Moved the allocation milestone to P3 per the requested phase scope. Implemented the four CP-SAT objectives, proof-aware stage stops, independent validation, deterministic explanations, baseline scoring, and the JSON CLI.
- OR-Tools 9.12.4544 was absent from the Python environments and cached wheels. The pinned installation failed and direct access to the package hosts was unavailable. Added an optional pinned installation and enabled it in the CI matrix. Local native tests for solver optimality, timeouts and scale were skipped.
- Ran the tiny exhaustive oracle over 170 feasible allocations. The reference objective tuple was weighted unmet 16, fairness 5,000, allocation distance cost 13, and rank cost 16.
- Ran six seed-42 comparisons. All eighteen FIFO, nearest-first and urgency-first plans passed validation. Each comparison explicitly reported the missing solver. The [allocation report](docs/OPTIMIZATION.md) records measured values, timings, and reproduction commands. The small CP-SAT timing target has no local measurement.
- Windows regression with Python 3.11.9 and Node.js 26.15.0 passed with 128 Pytest passes, 9 dependency skips, 1 Vitest pass, Ruff, pip check, and the TypeScript/Vite production build. No P4 work, pushes, or deployments occurred.

## December 17, 2026 · P3 native verification

- The root virtual environment now has OR-Tools 9.15.6755. Ran all 137 tests in 9.62 seconds with zero skips using a fresh project-local `--basetemp` under the ignored `test-results/` directory. No permission changes were needed. Ruff, pip check, Vitest, and the frontend production build passed.
- The native solver matched the exhaustive tiny-instance reference tuple `(16, 5000, 13, 16)`. Verified timeout behavior before and after obtaining a solver incumbent.
- Independently validated 28 exported CP-SAT and baseline plans in seven seed-42 comparisons. Small proved all four objectives in 0.686 seconds, with 1.427 seconds end to end for the comparison CLI. Medium proved all four in 1.063 seconds. Large retained its validated first-stage result at the 3-second budget and proved all four objectives in 20.240 seconds with a 30-second budget.
- The [allocation report](docs/OPTIMIZATION.md) records objectives, statuses, runtimes, and artifact locations. Native verification used the installed version because the pinned 9.12.4544 wheel was unavailable. The pin and allocator code were left unchanged.

## December 17, 2026 · P4

- Synchronized the optimization requirements with OR-Tools 9.15.6755 and the verified installed dependency versions. Confirmed the requirements with a no-index dry run, ran pip check, and reran P3 with a fresh project-local Pytest temp directory. All 137 P3 tests passed.
- Implemented optional and mandatory pickup and delivery routing with live vehicle capacity, eligible volunteers, return shifts, hard delivery windows, and explicit unassigned quantities. Added direct route replay, three routing baselines, and allocation-to-routing CLI export. The solver searches from the best independently validated baseline when a usable seed exists.
- Ran five seed-42 comparisons and independently validated all 20 results. Small routed 178/178 units in 3.009 seconds end to end. Medium routed 856/856, large 3,453/3,453, and the insufficient-transport fixture 87/178. Native results were feasible without a global proof. [Routing results](docs/ROUTING.md)
- Final Windows regression passed 150 Pytest tests in 14.27 seconds with a fresh project-local `--basetemp`, Vitest 1/1, Ruff, Ruff formatting on changed Python files, pip check, and the TypeScript/Vite production build. Benchmark and test artifacts stayed under the ignored `test-results/` directory. P5 has not started.

## December 17, 2026 · P5

- Implemented inventory repositories, conditional batch reservations and lifecycle writes, durable operation claims and receipts, persistent audit entries, and explicit expiration. Added local table setup, environment-based configuration, and contention tooling.
- Probed the existing loopback DynamoDB Local endpoint using dummy credentials. A signed `ListTables` call returned HTTP 200. Docker and WSL management were sandbox-denied. The session lacked boto3 and could not download the pinned SDK.
- Ran 12 cases on the real emulator via signed AWS JSON HTTP, exercising the same repository transaction construction. All passed, including conditional rollback, reservation and cancellation races, collection versus expiration, and recovery from a lost acknowledgement after commit. The boto3 transport run remains pending.
- The final 100-request benchmark on the same real emulator accepted 37 and rejected 63, with 3.867 requests/s, zero over-allocation, negative stock, duplicate reservations, or partial failed transactions, and 100% conservation. The initial harness required stock to sell out and rejected a valid underutilized run. The final checks measure integrity separately from contention or utilization.
- Windows regression passed 163 Pytest tests with a fresh Git-ignored `--basetemp`, with 12 boto3 integration parametrizations skipped. Ruff, pip check, Vitest, and the frontend build passed. The [inventory report](docs/INVENTORY.md) records latency, reconciliation, the transport distinction, PowerShell reproduction commands, and P4 limitations. P6 has not started.

## December 17, 2026 · P5 native SDK verification

- Verified imports with boto3 and botocore 1.45.2, synchronized the inventory dependency pins, and passed a no-index requirements dry run and pip check. All 12 previously skipped boto3 integration cases passed against DynamoDB Local.
- Compared boto3 pooling and fresh-connection signed HTTP on the same workloads. Before optimization, the 100-worker signed HTTP repeat made 5,905 calls on 5,905 sockets and retried 1,835 conditional conflicts. Boto3 made 2,461 worker calls on 99 new sockets, recorded 687 conflicts and retries, and reached 100 overlapping send-to-response intervals.
- Added process-local admission for overlapping reservations while preserving DynamoDB conditional transactions and durable operation receipts. Concurrency regression cases now use separate inventory service instances. After admission, the same 100-worker boto3 run retained 100 overlapping SDK intervals and delivered 37 successes, 63 stock rejections, 1.458 s p95, and 63.87 requests/s with zero retries. It showed zero inventory or transaction integrity violations and 100% conservation. The four-worker normal profile accepted all 100 requests with 134 ms p95.
- The benchmark CLI independently repeated the contention outcome. The full Windows regression passed 175 Pytest tests in 17.99 seconds with zero skips and a fresh project-local temp directory. Ruff, formatting, pip check, Vitest, and the frontend build passed. Eight measured profiles, retry and pool evidence, and raw artifact locations are recorded in the [inventory report](docs/INVENTORY.md). P6 remains pending.

## December 17, 2026 · P6

- Added typed disruption processing, immutable plan versions, durable event receipts, and one conditional transaction for plan publication and P5 inventory changes. Preserved unaffected, in-transit, and completed routes. Custody problems surface as explicit recovery records.
- Fixed the benchmark setup failure from calling `dataclasses.replace` on a Pydantic scenario. An earlier attempt had stopped with no usable CP-SAT incumbent while preparing the seed state. Kept the full generated presets, used a separate setup allocation budget, and cloned the verified initial DynamoDB records into every replay. Added regression coverage for the shared starting state.
- Fresh native boto3 benchmark incremental wall times were 1.241 s, 1.260 s, and 1.901 s. Small met the five-second target. Full recomputation exceeded the atomic action limit for small and medium and returned `UNKNOWN` without a usable allocation incumbent for large. All nine runs reconciled inventory. Raw results are in `test-results/p6-verified.json`. [Commands and measurements](docs/REPLANNING.md)
- All 208 Pytest tests passed in 46.93 s with zero skips and a fresh project-local temporary directory. Ruff, pip check, Vitest 1/1, and the production build passed.
- Scheduled independent multi-process P5 contention verification for P14. Process-local admission improves P5 performance, and DynamoDB transactions enforce correctness.

## December 17, 2026 · P7

- Replaced the P0 health server with FastAPI while preserving the legacy health response. Added versioned contracts, explicit local bearer authentication, scoped reads, DynamoDB-backed operation status, and an OpenAPI export.
- Verified P5 mutations and P6 planning via the API on DynamoDB Local. Forced a failure before publication and a worker failure after publication. Lease recovery replayed the original event once and preserved inventory and prior plan versions.
- Measured a 12.49 ms median over four reads, a 26.16 ms median over five mutations, 1.053 s for initial optimization, and 0.107 s for the recovery-required replan. Reconciled all 194 units. [Commands, samples, and solver statuses](docs/API.md)
- Verified 219 Pytest cases in 49.43 seconds with zero skips, Ruff, pip check, Vitest 1/1, and the TypeScript/Vite build. Installed the pinned API dependencies from compatible cached wheels after external PyPI access was denied. P8 remains pending.

## December 17, 2026 · P8

- Added SAM infrastructure for authenticated FastAPI, an EventBridge-triggered optimization worker, scheduled DynamoDB job recovery, encrypted storage, alarms, and an encrypted failure queue. Added an Amplify build configuration and environment-based API URLs.
- Verified asynchronous 202 acceptance, recovery after dispatch failure, duplicate delivery, stale-version rejection, retry exhaustion, and worker interruption before and after atomic plan publication using the Lambda handlers with native boto3 and DynamoDB Local.
- All 223 Pytest cases passed in 52.46 seconds with zero skips. Ruff, pip check, Vitest 3/3, and the frontend build passed. The local structural validator checked 29 template resources and their references.
- Docker configuration and engine-pipe access were denied, and SAM CLI and AWS CLI were absent. Linux image builds, compressed and uncompressed artifact measurements, native image tests, and SAM lint/build remain unverified. Confirmed compatible Linux wheel metadata and documented packaging, operator permissions, costs, and rollback. No AWS credentials or resources were used. [AWS report](docs/AWS.md)

## December 17, 2026 · P8 verification resumed

- Located SAM CLI 1.175.0 at its installed path and fixed the verification wrapper to resolve the Windows launcher. SAM template validation with lint exited 0. The session denied SAM's per-user metadata write, which did not change the validation result.
- SAM build reached the first Docker image build. Docker engine-pipe and Buildx access were denied. No Linux image or ZIP was produced. Native runtime checks and compressed and uncompressed artifact measurements remain pending. Confirmed the official Lambda packaging quotas and recorded commands for normal PowerShell. [AWS verification](docs/AWS.md#packaging-and-verification)
- Re-ran all 223 Pytest cases against DynamoDB Local in 55.85 seconds with zero skips, including API and worker handlers, replay, and interrupted worker recovery. Ruff, pip check, Vitest 3/3, and the frontend production build passed.

## December 17, 2026 · P8 manual result and P9

- Recorded the manual Linux integration build and four passing tests in 5.62 seconds, exit 0, with DynamoDB Local 2.6.1. Reported artifact sizes were 611,746,710 bytes uncompressed and 148,754,770 bytes compressed. The native dependency build check was cached. AWS deployment was outside the verification scope. [P8 report](docs/AWS.md)
- Added the WinterGrid shell, nine role-aware views, UI tokens and primitives, memory-only token sessions, generated API types, and bookmarkable polling of existing jobs. Connected the read-only operational views to the current API. [Frontend report](docs/FRONTEND.md)
- Passed 18 Vitest tests, the TypeScript/Vite production build, Ruff, and pip check. Backend regression passed 223 tests in 52.64 seconds with zero skips. A live Vite and FastAPI smoke test showed labelled synthetic data and a completed operation and verified HTTP 401 for an invalid token.
- Chrome and Edge failed to start a rendering process in the restricted session. Captures and browser-level keyboard and responsive verification remain pending. P10 remains pending.

## December 17, 2026 · P10

- Added a coordinator-only operations map projection, a Leaflet/OpenStreetMap view, resource and fulfillment breakdowns, route and custody inspection, and a chronological inventory audit. Volunteer markers use planned departure sites. Route overlays show estimated geometry.
- Added confirmed initial planning and supported disruption submissions, durable operation polling, before/after measures, solver proof labels, and recovery alerts. Verified the workflow against DynamoDB Local through plan publication, reservation collection, disruption, revised plan protection, and delivery completion.
- Passed 24 Vitest tests, the production build, Ruff, and pip check. The final serial backend run passed 223 tests in 59.50 seconds with zero skips. An earlier run timed out without a routing CLI allocation incumbent. Solver budgets and acceptance checks were left intact.
- Desktop and mobile screenshot attempts failed before rendering because Chrome's GPU process was denied. P9 and P10 visual verification remain pending. [Frontend verification](docs/FRONTEND.md#p10-verification)

## December 17, 2026 · P11

- Added mobile-first shelter requirements, shortages, delivery history and receipt confirmation, volunteer availability, assignment and recovery workflows, and coordinator oversight of demand, custody and operational alerts.
- Scoped requests, custody commands and operation status to the authenticated entity. Committed portal receipts with version guards and kept shelter receipt observations separate from P5 physical custody. Reused durable P6 jobs for volunteer disruptions.
- Verified against DynamoDB Local from shelter demand through planning, collection, a disruption with cargo in transit, delivery, shelter fulfillment and inventory reconciliation. Tested unauthorized and duplicate requests, stale and concurrent writes, invalid transitions, and volunteer recovery. All 227 Pytest tests passed in 66.71 seconds with zero skips. Vitest 27/27, Ruff, pip check, and the production build passed.
- Vite served the portal build locally. Chrome desktop and mobile attempts exited before rendering, so visual and browser-level accessibility acceptance remains pending for P9, P10 and P11. P12 remains pending. [Portal verification](docs/FRONTEND.md#p11-shelter-and-volunteer-portals)

## December 17, 2026 · P12

- Added coordinator-triggered Open-Meteo and OSRM refreshes, a conditional DynamoDB permit and cache, cold urgency configuration, OSRM matrix costs in OR-Tools, and Haversine fallback. Published routes retain provenance. The map loads road shapes separately and shows attribution, model and retrieval times, and weather-adjusted urgency. [Provider guide](docs/PROVIDERS.md)
- The mock-response API workflow verified OSRM distance totals, delivery deadlines, vehicle capacity, stale geometry versions, and inventory conservation. After collection, a new unreachable leg required recovery and kept the original protected booking in transit.
- Ran `..venvScriptspython.exe -m pytest -q --basetemp=<fresh test-results directory>` on Python 3.11.9. Result was 207 passed, 39 DynamoDB-dependent skips, and three native SWIG deprecation warnings in 70.81 s. On Node.js 26.15.0, Vitest passed 29/29 and the production build passed. Ruff and pip check passed.
- Docker Compose could not access the engine pipe and WSL distro access was denied. The separately enabled DynamoDB case timed out at table creation. Direct probes and the actual HTTPS adapter could not connect to either public provider. The adapter took the expected offline fallback in each case. The provider guide records verified usage restrictions and the full DynamoDB rerun command. [Verification scope](docs/PROVIDERS.md#verification-scope)

### P12 verification after DynamoDB Local restart

- Enabled `WINTERGRID_RUN_DYNAMODB_TESTS=1` and ran the complete Pytest suite against `http://127.0.0.1:8000` with a fresh Git-ignored `--basetemp`. All 246 tests passed in 76.40 s with zero skips and three SWIG deprecation warnings.
- With fixture responses and real DynamoDB Local, verified the weather, OSRM matrix and route shape cache, rate limiting, stale fallback, protected recovery, and inventory conservation. An independent boto3 client confirmed persisted weather was reused without an upstream request and excluded from planning after expiry.
- Attempted live Open-Meteo once and OSRM twice via the production adapter with a 20-second cap per provider. Each socket connection raised `PermissionError`. Both providers returned the fallback outcome `unavailable`. [Provider verification](docs/PROVIDERS.md#verification-scope)

## December 17, 2026 · P13

- Froze the paired benchmark protocol, host details, and two seeds before the final run. Recorded 134 attempts including 54 real DynamoDB Local disruption runs. Produced raw JSON and CSV, reproducible commands, a machine-readable summary, and three comparison charts. The coordinator Analytics workspace now reads the summary from the API. [Benchmark results](docs/BENCHMARKS.md)
- Found that all 18 full replans hit the 100-action atomic cap and retained prior plans. Incremental published all 18 with zero hard-constraint violations and preserved both protected bookings in every clone. Ten runs per strategy required recovery. Recorded P3 time-limit outcomes, require-all infeasibility and native routing failures.
- Separated transport scarcity with shared allocations. Unit-sized lots gave no benefit with 1,399 g vehicles and reduced returned coverage in both mixed-capacity cases. The initial split-by-allocation probe failed duplicate-arc validation on both seeds, and the final diagnostic uses the existing routing lot builder with a benchmark-only quantity limit.
- Pytest passed 248 tests in 73.14 s with zero skips against DynamoDB Local. Ruff, pip check, Vitest 30/30, the API contract check and the frontend production build passed. P14 multi-process contention verification remains pending.

## December 17, 2026 · P14

- Hardened Cognito access-token claim checks and administrator-managed group bindings behind API Gateway JWT verification. Cloud demo auth remains disabled. Added HTTPS-only production CORS, request limits, header and authority validation, and sanitized HTTP and worker logs. OpenAPI and the frontend group hints were updated. [Security](docs/SECURITY.md)
- Verified 128 simultaneous submissions from eight independent processes with 122 observed in flight. 37 accepted, 91 stock/demand rejections, and 217 retried conditional conflicts. p50/p95/p99 were 5,902.5/6,726.2/6,977.7 ms at 17.09 requests/s. Both waves reconciled every inventory bucket and every successful booking without duplicate or partial writes. [Reliability results](docs/RELIABILITY.md)
- Ran 269 backend tests with zero skips in 93.33 s against DynamoDB Local. Ruff, pip check, Vitest 30/30 and the production build passed. Template structure and direct CloudFormation lint passed. Windows Lambda handler tests covered recovery and no partial publication after interruption.
- The full advisory feeds and patched packages were inaccessible. Targeted maintainer review identified unresolved Vite and Starlette issues and workstation packaging advisories. Docker access blocked a new Linux image and measurements. Headless Chrome and Edge produced no screenshots. The security, AWS and frontend guides record the rerun commands and release limitations. P15 was not started.

### P14 dependency-remediation rerun

- PyPI, the npm registry, and OSV remained unreachable over HTTPS. The patched packages could not be downloaded, and the Python and npm audits produced no reports. Existing pins and the npm lockfile were preserved. Maintainer metadata confirmed the candidate set, including FastAPI 0.165.2 to address the high-severity request-parameter advisory in the existing FastAPI pin. [Advisory table and installation commands](docs/SECURITY.md#scans-and-unresolved-advisories)
- Against the existing dependency set, all 269 backend tests passed in 88.60 s with zero skips using DynamoDB Local. Ruff, pip check, all 30 Vitest tests, the API contract check, and the production build passed. The completed contention waves were not repeated.
- Added exact commands for the patched-stack regression and audits, [Linux build verification](docs/AWS.md#linux-build-verification-after-dependency-remediation), and [browser verification](docs/FRONTEND.md#browser-screenshots-after-dependency-remediation). No P15 work was started.

### P14 patched dependencies and installation

- Synchronized the installed FastAPI 0.168.2 and Starlette 1.10.0 with the Python and Lambda pins. Kept Windows-only colorama behind its environment marker. Confirmed Vite 8.4.4, Vitest 4.1.12, Rolldown 1.5.1 and the Windows/Linux optional bindings match the checked-in npm lockfile. The manual npm audit reported zero vulnerabilities and a 460 ms build. Reproduced a clean offline npm install from the lock and local cache.
- Recovered the complete Windows CPython 3.11 wheelhouse from the pip cache. The Linux cache lacks platform wheels and Lambda runtime packages. Documented exact [Linux wheelhouse and build verification](docs/AWS.md#complete-and-verify-the-synchronized-linux-wheelhouse). Docker Desktop and PyPI were inaccessible in this session.
- Regenerated OpenAPI and client types. The patched stack passed 269 Pytest tests in 83.00 s with zero skips, Ruff, pip check, 30 Vitest tests, and the 625 ms production build. The live Python audit and independent npm audit retry were blocked at their registries. Existing 100- and 128-request stress measurements were left intact. [Security verification](docs/SECURITY.md#scans-and-dependency-remediation)

## December 18, 2026 - P14 offline Linux integration

- Recorded the successful manual Linux wheelhouse download and offline resolution. The Lambda runtime image measured 613,710,374 bytes uncompressed and 149,081,807 bytes compressed. Native CP-SAT returned OPTIMAL and routing passed. The manual integration build hit a timeout at files.pythonhosted.org while installing development dependencies.
- Changed the integration stage to mount the Git-ignored Linux wheelhouse read-only and install the pinned development dependencies with networking disabled, no package index, wheels only, and pip check. The Docker context exception admits only Linux wheel files in the wheelhouse. The Lambda runtime stage and pinned dependencies were preserved.
- Offline resolution for the CPython 3.11 Linux x86-64 runtime and development requirements passed on the Windows host. Ruff and pip check passed. Docker engine and buildx access denied the amended image build and prevented starting DynamoDB Local. The host test file reported 16 passed and four DynamoDB connection errors. [Manual rerun](docs/AWS.md#december-18-runtime-and-offline-integration-verification)

### P14 final container security remediation

- Recorded the supplied Linux integration result of 20/20 in 15.32 s, successful runtime pip check, excluded development packages, and credential scan with 167 files, 73 history blobs and zero matches. These measurements precede the final Debian and bootstrap changes.
- Analyzed the baseline Trivy JSON for the P14 Linux runtime. It contained 442 findings, including two critical and 95 high. The advised fixed versions covered 53 Debian and 10 Python findings. Added an unfiltered comparison command and recorded runtime applicability and remaining risks. [Security review](docs/SECURITY.md#p14-final-container-security-review)
- Pinned the official Python 3.11.18 Bookworm amd64 digest and hash-verified pip 26.3.1 and setuptools 84.2.1 in the Linux wheelhouse. Inspected the patched vendored jaraco.context 6.1.0 and wheel 0.46.3. Added signed Debian repository upgrades with verified package floors and retained the package and wheel inputs in the image. Application, solver and Lambda package pins are unchanged. Runtime and integration Python installs run offline.
- Host regression passed 269 backend tests in 109.51 s with zero skips, Ruff, pip check, Vitest 30/30 and the production build. Docker engine and buildx permissions blocked the hardened runtime build and Linux integration. Trivy execution was denied, so the after scan was left pending. The manual sequence rebuilds, checks native libraries and runtime isolation, measures the image and retains before/after reports. [PowerShell verification](docs/AWS.md#final-container-security-rebuild-and-scan)

### P14 manual verification closeout

- Recorded manual Linux integration against DynamoDB Local at 20/20 in 6.62 s. Native CP-SAT returned `OPTIMAL`, routing smoke passed, and runtime pip check and dependency isolation passed. The image measured 683,071,186 bytes uncompressed and 165,531,160 bytes as a compressed Docker archive.
- Recomputed the comparison from the paired Trivy 0.77.0 raw reports and matched the saved JSON. Total findings fell from 442 to 382, high from 95 to 76, and rows with fixed versions listed from 63 to 3. Confirmed the archive OCI digest matches the rebuilt report and size record.
- Traced all three setuptools 70.3.0 rows to the embedded SBOM from the hash-pinned pip 26.3.1 wheel. Archive inspection confirmed the `pkg_resources` subset, installed setuptools 84.2.1, and distinct inactive `ensurepip` wheels. The three advisories affect paths outside the vendored subset. Retained all findings and the upstream wheel. [Advisory and runtime assessment](docs/SECURITY.md#setuptools-findings-and-the-sbom-warning)
- Prepared local P9–P11 browser acceptance commands. Browser rendering and keyboard verification and the live Python dependency audit remain pending. Existing regression evidence was retained. [Browser acceptance commands](docs/FRONTEND.md#p14-browser-verification)

### P10 browser acceptance follow-up

- Read operation `98f21afe-6c68-4ac9-947a-2f9a52278445` and the preceding planning audit from DynamoDB Local. The preceding three-demand attempt returned allocation `UNKNOWN` and consumed `planning.requested/operations` version 1 with no replacement. The browser's follow-up payload selected `demand-0001` (Shelter 001 Blanket) at expected plan version 1. The API also assigned event version 1. The worker accepted the plan version, then rejected the event at the stream cursor before calling either solver. A first Blanket attempt on an untouched fixture succeeded with the default solver budgets.
- Reproduced the stale result on a fresh real DynamoDB Local table by forcing the preceding allocation to time out, then sending the same snapshot, submit, poll, run and poll requests as the UI. The API now derives each new initial event version from the durable cursor. It keeps existing job IDs and payloads stable on replay, and the worker still checks both plan and event versions before atomic publication. The tracker caption now follows the result's event type.
- Retested over loopback HTTP using Uvicorn across a restart on the same DynamoDB Local table. The first operation retained plan 1 and returned `UNKNOWN`. The Blanket retry used event version 2 and published plan 2 with allocation `OPTIMAL`, routing `FEASIBLE`, one route, 10 of 178 units covered, and 10 units reserved with conserved inventory. Backend API, replanning and cloud suites passed 78 tests in 59.14 s with zero skips. Five targeted Vitest tests, production build, Ruff and pip check passed. Chrome failed before rendering because the GPU process was denied. [Manual browser retest](docs/FRONTEND.md#retest-initial-planning-after-a-failed-operation)

### P10 basemap fallback and browser polish

- Found that toggling tiles disposed the Leaflet map and reset its loaded flag. The cached library could resolve in the same React update, leaving the replacement map without an overlay redraw. The map now persists while the optional raster tile layer is removed or reattached. The tile adapter ignores errors from detached layers. OpenStreetMap attribution, map controls and the keyboard inspector remain available.
- Switched route polylines to Leaflet's Canvas renderer to avoid browser focus rectangles around interactive SVG paths. Replaced the fixed auth toast with a polite session announcement in the header and added a local 32 × 32 ICO. Vite served `GET /favicon.ico` with HTTP 200 and `image/x-icon`.
- Added Leaflet 1.9.4 to the npm lockfile using the registry's published SHA-512 integrity. Its JavaScript and CSS imports now go through Vite, replacing both unpkg requests. npm registry requests were denied in the sandbox, and Vite could not resolve the missing local package during production build. All 33 Vitest tests, TypeScript and OpenAPI consistency passed. Chrome still failed before rendering. [Manual map retest](docs/FRONTEND.md#manual-map-fallback-retest)

### Final pre-deployment cleanup

- Recorded the manual browser planning retry, basemap overlay preservation, custody and recovery from plan 2 to 3, delivery, volunteer availability restoration and shelter receipt of 10 blankets. Inventory reconciled to 184 available, 0 reserved, 0 in transit, 10 delivered and 194 received. The manual frontend run passed 33 tests, production build and npm audit with zero findings.
- Derived the assignment badge from observed custody before considering the published route pause. Distinguished unallocated, allocated pending delivery and delivered quantities. Exposed the existing receipt timestamp in the OpenAPI shelter projection and displayed it alongside the synthetic delivery timestamp. The real DynamoDB Local portal test verifies both clocks, durable replay, and unchanged inventory when a shelter records its receipt.
- Ran all 271 backend tests in 86.57 s with zero skips, Ruff and pip check. With an inherited API URL deliberately set, Vitest passed all 36 frontend tests. TypeScript, OpenAPI consistency and the production build passed and emitted local Leaflet assets. Browser rendering of the final labels remains pending.
- SAM validation exited 0 and the local reference check verified 29 resources. SAM reported sandbox permission warnings for its per-user metadata. Docker engine access was denied. Added the final local Lambda rebuild, integration and unfiltered scan commands, P15 approval and hosted verification checklist, and a USD pilot cost estimate. No cloud resources were created. [Release checks](docs/AWS.md#final-local-lambda-release-checks)

### P14 release closeout and P15 preparation

- Reconciled the final runtime inspection, both Trivy 0.77.0 raw scans and the saved comparison. The runtime and SAM candidate are different Linux amd64 images. The runtime ID matches the inspection and the SAM build metadata and template point Api, Worker and Recovery to the scanned tag. Each scan has the same 382 rows, including 2 critical, 76 high and 3 rows with listed fixes. No findings were suppressed. [Final security evidence](docs/SECURITY.md#p14-final-predeployment-evidence)
- Read the retained integration log confirming 20 passed in 8.91 s. Recorded supplied exit 0, successful SAM BuildKit build, candidate native solver and pip checks, and manual Python and npm audits reporting zero known vulnerabilities. Carried forward 271 backend tests with zero skips, 36 frontend tests and the 194/194 inventory reconciliation. The broader browser checklist and confirmation of the latest text and status changes remain pending.
- Made `scripts/aws.py sam-build` select BuildKit explicitly. Added an integration log option that combines stdout and stderr in Python and preserves the native exit code. Updated the PowerShell commands to call the wrapper without a PowerShell stderr pipeline.
- Prepared the restricted synthetic pilot commands for temporary credentials, budget alerts, Cognito, ECR, CloudFormation change-set review, password-protected Amplify hosting, smoke checks and teardown. Provisioning, deployment and remote pushes await approval. [P15 runbook](docs/P15_DEPLOYMENT.md)
- Targeted local checks verified the BuildKit arguments, merged output and exit codes 0 and 11, all three Cognito role bindings, and the digest-pinned template shape. Ruff and PowerShell syntax validation passed. The existing regression, integration and native smoke runs were retained.

## December 19, 2026 · Pre-submission review (`review/improvements`)

- Reviewed functionality, UI/UX, security, performance and deployment readiness. `main` is unchanged. Deployment and pushes to `main` remain unapproved.
- **Deployment blocker fixed.** `npm ci` failed on Node 24.13.1 / npm 11.8.0 because `package-lock.json` lacked the bundled `@emnapi/core` and `@emnapi/runtime` entries of the optional Tailwind WASM package. Amplify runs `npm ci` on Node 24. Resynchronized with `npm install --package-lock-only`. Only optional WASM bundle entries and `peer` flags changed, and no installed package version changed.
- **One-command demo.** Added `WINTERGRID_STORAGE=memory`, which uses the atomic, version-checked `InMemoryRepository` and is rejected outside local mode. Added `scripts/dev.py demo`, which starts the API and Vite directly, seeds the fixture, creates fresh per-run tokens and stops both processes together. The Vite dev server receives demo personas, and production builds drop them. A build with a canary token set confirmed that the token is absent from `dist`.
- **UX.** Added persona sign-in, a Command Center walkthrough that advances with the plan version, and quick selection by urgency for the initial plan (capped at 50 requests). The top bar shows the persona name.
- **Security.** API responses now carry `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. `customHttp.yml` defines CSP, HSTS, framing, referrer and permissions headers for Amplify Hosting.
- **Cleanup.** Removed a stray root file named `caffold and P1 domain models` that contained pasted `git` output.
- **Environment note.** This host exported `PYTHONPATH` pointing at Python 3.14 site-packages, which shadowed the 3.11 venv and made pip skip pinned packages. Reinstalled with it unset. The demo launcher sets `PYTHONPATH` explicitly.
- Checks: 230 backend tests passed with 46 DynamoDB Local cases skipped because Docker is unavailable. Ruff, pip check, the unchanged OpenAPI export, Vitest 40/40 and the production build passed. A manual in-memory browser run covered persona sign-in, plan 1 → 2 (OPTIMAL allocation, 47/178 units), volunteer withdrawal 2 → 3 with coverage retained, the map, and the volunteer portal at 375 px. The zero-skip run followed the same day.
- **Zero-skip regression.** Ran DynamoDB Local from the official Java distribution, with its SHA-256 verified against the published checksum, in memory on loopback port 8000 with Java 23.0.1. Docker was unavailable. With `WINTERGRID_RUN_DYNAMODB_TESTS=1`, all **276 backend tests passed with 0 skips** in 127.17 s.
- **Runbook.** The ECR step now reads the image ID from the newest `predeploy-lambda-*` scan and requires operator confirmation, replacing the pin to the pre-change image `sha256:78aeb4bd…`. The Amplify upload step applies `customHttp.yml` with `--custom-headers file://customHttp.yml`. Added [the pre-deployment checklist](docs/PRE_DEPLOY_CHECKLIST.md). The PowerShell blocks parse without errors. The Lambda image rebuild and scan need Docker and are left to the deployer.
