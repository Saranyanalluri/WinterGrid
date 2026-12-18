# Reliability and operational verification

## Independent reservation contention

The runner uses Windows' spawn model and is also usable on Linux. Each process creates a separate boto3 client and InventoryService against a transient DynamoDB Local table. All request threads enter a common barrier. Process-local admission locks cannot coordinate across the eight processes. InventoryService conditional writes and the DynamoDB transaction remain the correctness authority.

```powershell
docker compose up -d dynamodb
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_ENDPOINT = 'http://127.0.0.1:8000'
.\.venv\Scripts\python.exe scripts/dev.py inventory benchmark --requests 100 --processes 8 --stock 37 --output test-results/p14-contention.json
.\.venv\Scripts\python.exe scripts/dev.py inventory benchmark --requests 128 --processes 8 --stock 37 --output test-results/p14-contention-128.json
```

Both waves reserved two resource types per operation. The blanket ledger started with 37 units, while the winter-kit ledger started with one unit per request. Latency is measured from each request start to its final outcome. Throughput uses the barrier release to the last outcome. Peak overlap uses measured process-monotonic timestamps. The second wave was necessary because only 97 of the first 100 synchronized requests overlapped on this host.

| Requests | Peak in flight | Accepted | Stock/demand rejected | Other failures | Write conflicts and retries | p50 ms | p95 ms | p99 ms | Requests/s |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 97 | 37 | 63 | 0 | 228 | 5,736.5 | 6,484.9 | 6,618.5 | 14.63 |
| 128 | 122 | 37 | 91 | 0 | 217 | 5,902.5 | 6,726.2 | 6,977.7 | 17.09 |

Both waves preserved 100% inventory. Each ended with 37 reserved and zero available blankets. Winter kits ended with 37 reserved and 63 or 91 available, respectively. Both waves recorded 74 audit entries, zero duplicate reservations, no negative stock, no over-allocation, and no partial failed transactions. Verification reconciled batch, delivery, demand, audit and ledger records against each request outcome. These are local synthetic contention measurements. Process scheduling, per-process admission and DynamoDB Local all contribute to request time.

## Worker recovery and atomic publication

EventBridge events are versioned and typed before use. Only a persisted operation ID is read from the queue. A conditional five-minute lease fences completion, while the worker timeout in the SAM template is 180 seconds. Interrupted work becomes eligible through the indexed recovery scan. Replaying an event after publication returns the persisted event result, including after a lost result write. Before publication, a retry can safely rerun a pending operation or explicitly exhaust its budget. Failure-to-dispatch keeps the operation durable. The EventBridge and Lambda async failure paths use a dedicated queue. DynamoDB also retains request fingerprints and plan versions for request replay and conflicts.

Windows handler integration against DynamoDB Local verified dispatch failure and replay, stale versions, and interruption before and after publication. Additional tests force a replacement over the transaction action limit and verify the previous immutable plan and the collected batch and ledger remain intact. The P13 full-width benchmark also hit the real 100-action policy in 18 candidates. No replacement was split into partially published transactions. Tests use controlled interruption and expired leases. They do not model an AWS-managed network outage.

## Provider resilience

The existing provider contract tests exercise invalid responses, eligibility and expiry of cached observations, bounded retries, private-host rejection and rate limiting. Real DynamoDB Local integration supplies fixture provider responses and verifies offline costs, publication with cached costs, and protected cargo when a road becomes unavailable. Live provider behavior remains separately documented for P12. [Provider verification](PROVIDERS.md#verification-scope)

## P14 regression

With `WINTERGRID_RUN_DYNAMODB_TESTS=1` and a fresh Git-ignored `--basetemp`, **269 tests passed in 93.33 s with zero skips**. There were three native SWIG deprecation warnings. Ruff, pip check, Vitest **30/30**, OpenAPI contract and the frontend production build passed. The suite also runs a smaller real-DynamoDB contention case across three spawned processes. The measured 100- and 128-request waves remain separately reproducible with the commands above.
