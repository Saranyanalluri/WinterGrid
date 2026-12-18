# Atomic inventory and reservation management

P5 keeps a P1 inventory ledger for each collection-center/resource pair and stores multi-resource reservation batches in a DynamoDB table. The in-memory adapter uses the same repository contract and conditional transaction rules for unit tests. Local commands use dummy credentials and an HTTP loopback endpoint. Cloud mode targets an existing table in the configured region and uses the SDK credential chain.

## Transaction and lifecycle

A reservation accepts P1 allocations with optional expected inventory and demand versions. It reserves stock, commits demand, creates one P1 delivery per allocation, and records the batch in a single `TransactWriteItems` call. Cancellation and expiration release every line and reopen its demand together. Collection moves all lines from reserved to in transit. Delivery moves all lines from in transit to delivered and completes the delivery records. Terminal states remain immutable.

Every stock mutation also writes an immutable audit entry per changed ledger. It records the operation, versions, received quantities, and before/after values for all four buckets. Each transition conserves `available + reserved + in_transit + delivered = received_quantity`. A new receipt increases both available and received by the same amount. Positive allocations are capped by outstanding demand and available stock. A persistent delivery key derived from the allocation ID blocks reusing that allocation.

Work is planned from a transactional read, then applied with exact version conditions or item-absence conditions. Multiple writes to one ledger or demand are coalesced into one conditional write. Explicit stale versions are rejected. Without an explicit version, a conflict can re-read and recompute against the new snapshot. A request that would exceed the 100-action or 4 MiB transaction limits or the 400 KiB item limit is rejected instead of split. The current P1 snapshots embed reservation and allocation history, so the item size is also a per-ledger or per-demand bound. [DynamoDB transaction limits](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_TransactWriteItems.html)

## Idempotency and recovery

Before applying a command, the service conditionally binds its operation ID to the hash of its canonical JSON payload. A conflicting payload fails even if the first command never got beyond that claim. The final receipt, inventory and demand writes, lifecycle updates, and audit entries commit in one transaction. Replaying a completed operation returns its original receipt. A rejected business operation leaves the claim pending, so its exact payload can be retried against newer data when appropriate. Explicit versions still apply.

The application retries conflicts and transient failures up to 32 attempts with jittered exponential backoff, capped at 80 ms. On an ambiguous write outcome, it reads the durable operation record before interpreting the result. If retries and reconciliation cannot resolve the outcome, the caller receives an explicit unknown-outcome error and can resubmit the exact command with the original ID. DynamoDB client request tokens supplement the conditional writes. The operation record supplies idempotency beyond the token window. [DynamoDB idempotency and transaction conflicts](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html)

Run `inventory expire` periodically with the current time. It uses a paginated table scan filtered to batch records, processes due reservations in expiration order, and uses deterministic expiration operation IDs. Commands take a trusted UTC operation time from the calling application. At the expiration boundary, collection is rejected. Expiration and collection compete on the stored batch version, so only one can move stock. The worker actively releases stock. The current Compose service runs DynamoDB Local in memory. Database records survive application restarts within the running emulator, and a persistent DynamoDB deployment retains them across database service restarts.

## PowerShell verification

Run from the repository root. If DynamoDB Local already answers on port 8000, use that instance. To start an instance, use the project Compose service, which publishes the port only on `127.0.0.1`.

```powershell
docker compose up -d dynamodb
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-inventory.txt
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_ENDPOINT = 'http://127.0.0.1:8000'
$env:WINTERGRID_DYNAMODB_TABLE = 'wintergrid-inventory'
.\.venv\Scripts\python.exe scripts\dev.py inventory probe
.\.venv\Scripts\python.exe scripts\dev.py inventory init
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
New-Item -ItemType Directory -Force test-results | Out-Null
$wgBase = Join-Path (Get-Location) ('test-results/p5-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q --basetemp $wgBase
.\.venv\Scripts\python.exe scripts\dev.py inventory benchmark --requests 100 --stock 37 --output test-results\p5-benchmark.json
```

Provisioned test and benchmark tables have unique local names and are deleted after their runs. The table initializer and benchmark reject cloud mode. Set `WINTERGRID_DATABASE_MODE=cloud`, `WINTERGRID_DYNAMODB_TABLE`, and `WINTERGRID_AWS_REGION` for an existing cloud table and omit the local endpoint. The repository has no cloud provisioning command. No credentials need to be placed in the repository.

## Measured verification

The root virtual environment imported boto3 and botocore 1.45.2. Dependency pins match the installed SDK stack, and the no-index requirements dry run and `pip check` passed. All 12 boto3 integration cases passed against DynamoDB Local at `127.0.0.1:8000`. The full regression passed with zero skips.

### Workloads and results

Each run submitted 100 two-resource reservations against the same two inventory ledgers and two demand records. The normal profile used four concurrent workers and stock for all requests. The contention profile released 100 workers together with 37 blankets and 100 winter kits. Each comparison used a fresh local table. The signed HTTP comparator opened a socket for every call. Boto3 used one client and its connection pool. Each row is a single measured Windows / CPython 3.11.9 run. Latencies cover each worker's reservation call, and throughput is wall-clock requests per second including rejected requests.

| Profile | Adapter | Service | Accepted / rejected | p50 (s) | p95 (s) | p99 (s) | Requests/s | Conditional conflicts / retries |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | boto3 | baseline | 100 / 0 | 0.087 | 0.439 | 0.632 | 24.78 | 122 / 122 |
| Normal | boto3 | optimized | 100 / 0 | 0.101 | 0.134 | 0.147 | 39.17 | 0 / 0 |
| Normal | signed-http | baseline | 100 / 0 | 0.132 | 0.431 | 0.547 | 21.57 | 111 / 111 |
| Normal | signed-http | optimized | 100 / 0 | 0.132 | 0.229 | 0.248 | 27.92 | 0 / 0 |
| Contention | boto3 | baseline | 37 / 63 | 7.626 | 7.929 | 7.957 | 12.53 | 687 / 687 |
| Contention | boto3 | optimized | 37 / 63 | 1.069 | 1.458 | 1.505 | 63.87 | 0 / 0 |
| Contention | signed-http | baseline | 37 / 63 | 21.532 | 21.586 | 21.625 | 4.62 | 1,835 / 1,835 |
| Contention | signed-http | optimized | 37 / 63 | 1.603 | 2.125 | 2.179 | 41.24 | 0 / 0 |

The optimized boto3 normal profile met the 2-second p95 target at **0.134 s**. The optimized boto3 contention profile was separate and measured **1.458 s p95**, with 23.63 accepted reservations/s. The standard benchmark CLI independently repeated contention with 37 accepted, 63 stock rejections, 0 retries, and **1.511 s p95**. Run the normal profile with `inventory benchmark --requests 100 --stock 100 --workers 4`. Running with `--stock 37` and omitting `--workers` reproduces the simultaneous contention profile. Benchmark JSON includes launch delay, worker concurrency, retry types, and requested and observed backoff.

### Latency investigation

- The earlier signed HTTP median of **25.772 s** was consistent with the slow path observed in the matched repeat. Fresh-connection signed HTTP made **5,905 worker calls on 5,905 new sockets**, with **1,835 conditional-write conflicts and retries** in the repeat. The same pre-change workload with boto3 made **2,461 worker calls on 99 new sockets** and recorded **687 conditional-write conflicts and retries**. The same shared-key workload produced differing conflict counts as call timing changed, so the end-to-end difference cannot be assigned to pooling alone.
- The boto3 client uses a 128-connection pool. Before and after the change, the contention run used 100 distinct worker threads, reached 100 active reservations, and recorded 100 overlapping SDK send-to-response intervals. Normal runs reached four concurrent requests. Before optimization, contention p95 launch delay was **0.117 s** on boto3 and **0.035 s** on signed HTTP. Sleep overshoot was visible under load. The boto3 run scheduled **14.023 s** of aggregate backoff and measured **47.128 s** across all its threads. The signed HTTP repeat scheduled **58.805 s** and measured **66.170 s**. These are sums across workers, not wall-clock elapsed time.
- Process-local admission now coordinates overlapping reservation mutations by their stock and demand keys. It covers snapshot planning and the write, with claim reads and writes, retry sleeps, and unrelated work outside the gate. DynamoDB still checks versions and commits the reservation, receipt, and audit entries atomically. Tests for competing workers use independent service instances, which do not share admission locks. The optimized runs recorded zero conditional conflicts, zero native `TransactionConflict` errors, and zero backoff. The pre-change runs observed conditional conflicts and zero native `TransactionConflict` errors. The optimization removes same-instance retry churn. Competing application instances still use the existing bounded retry policy.

Raw reports and the diagnostic harness are under the ignored `test-results/p5-resume/` and `test-results/p5_measure.py` paths. The measurements describe a single local emulator and one service instance. They do not establish cloud or multi-process throughput.

### Inventory reconciliation

| Profile | Resource | Received | Available | Reserved | In transit | Delivered |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Contention | Blanket | 37 | 0 | 37 | 0 | 0 |
| Contention | Winter kit | 100 | 63 | 37 | 0 | 0 |
| Normal | Blanket | 100 | 0 | 100 | 0 | 0 |
| Normal | Winter kit | 100 | 0 | 100 | 0 | 0 |

Every run had **zero over-allocation, negative inventory, duplicate reservations, or partial failed transactions**, and **100% inventory conservation**. Contention produced 74 audit entries and normal traffic produced 200. Each accepted request reconciled to a batch, both reservations, both demand commitments, both delivery records, and both audit entries. Rejected requests produced none of those writes.

## P4 constraints carried forward

Routing uses fixed, indivisible delivery lots once the allocation has been split. Under transport scarcity the measured feasible route covered 87 of 178 allocated units. The measured P4 solutions did not carry a global optimality proof. See [routing results](ROUTING.md).
