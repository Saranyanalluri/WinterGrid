# AWS infrastructure and local verification

P8 defines the backend in [the SAM template](../infra/template.json). The stack uses API Gateway HTTP API payload format 2.0, three Python 3.11 x86-64 Lambda handlers, a shared DynamoDB table, EventBridge, an encrypted SQS failure queue, and CloudWatch. Amplify build configuration is versioned separately in [amplify.yml](../amplify.yml). This phase was exercised locally.

## Request, execution, and recovery

1. FastAPI validates the caller and durably records the incoming request and expected plan version. It sends only the operation ID and schema version to EventBridge and returns HTTP 202 with the operation ID. Clients poll `GET /api/v1/operations/{operation_id}`.
2. A rule on the stack's bus invokes the optimization worker. Its conditional write claims the job with a five-minute lease. P6 still owns the planning, event deduplication, optimistic checks, inventory changes, and atomic publication. The worker records the P7 operation result separately, so a crash after publication can be reconciled using the durable P6 event result.
3. Every minute, the recovery Lambda queries the sparse `operation-due` index for up to 10 pending, deferred, or lease-expired jobs and republishes their IDs. Persistence remains authoritative if dispatch fails or only part of an EventBridge batch is accepted. Recovery and duplicate deliveries recheck the authoritative job record. After five worker attempts or expired leases, the handler reconciles any published result before reporting `retry_exhausted`.
4. EventBridge target delivery and Lambda asynchronous invocation each have bounded retries and send undeliverable events to the same encrypted failure queue. The message format depends on which layer sent it. The queue has 14-day retention. CloudWatch alarms cover API failures, Lambda errors, worker throttles, queued failures, dispatch errors, and exhausted operations. An optional SNS ARN enables operator notifications.

The API times out after 27 seconds. The optimization worker has 180 seconds and defaults to two concurrent invocations. The recovery Lambda has 15 seconds and one reserved slot. Allocation and routing have separate configurable limits, defaulting to 10 and 4 seconds. The DynamoDB table uses on-demand capacity, AWS-managed encryption, point-in-time recovery, and retention on stack deletion or replacement. A single table keeps the P5/P6 atomic writes in the existing transaction boundary. Old jobs created before P8 lack recovery index fields until rewritten. Drain them with the existing local runner or account for them in a migration before switching a populated table.

## Security and IAM

API Gateway verifies bearer JWTs against the configured Cognito user-pool issuer, audience and access-token scope. The adapter applies the documented Cognito group binding and validates access-token use and claims. Administrators manage the entity-linked groups; users cannot grant themselves a role. See [security configuration](SECURITY.md). The ASGI adapter consumes the gateway's verified request context and the application enforces resource ownership. Public paths cover health, readiness, and preflight. Cloud mode omits the operation runner route and rejects local demo authentication. The worker and recovery functions have no HTTP integration. Restrict direct Lambda invokes by IAM because the HTTP handler trusts authorizer context provided by API Gateway. [API Gateway JWT authorizers](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html)

| Runtime role | Permissions and scope |
| --- | --- |
| API | Get and conditional put/check operations and scans on the stack table. Put only WinterGrid optimization request events on the stack bus. Write its own log streams. |
| Worker | Get and conditional put/check operations on the stack table. Send asynchronous failures to the stack queue. Write its own log streams. |
| Recovery | Query the recovery index, publish optimization requests to the stack bus, send asynchronous failures to the stack queue, and write its own log streams. |
| EventBridge | Invoke each target only from its rule. The failure queue policy permits sends from those two rule ARNs. |

DynamoDB authorizes each operation inside a transaction using the underlying item permissions. Its condition checks require the separate `ConditionCheckItem` action. [DynamoDB transaction IAM](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html)

A future operator needs STS caller identity, stack and change-set management, and the scoped service management permissions CloudFormation needs for resources in the template. Use a separate CloudFormation service role where available and scope `iam:PassRole` to that role or the stack execution roles as appropriate. The service role needs to manage the Lambda functions and invoke permissions, API and authorizer, EventBridge rules and bus, DynamoDB table, SQS queue and policy, CloudWatch resources, and the three IAM roles. Permit use of the API Gateway service-linked role if the account needs it. Limit artifact credentials to ECR authentication and image pushes to the three chosen function repositories. The optional operator seed command needs describe-stack access and get/put/condition-check access to the retained operations table. The use of an external OIDC issuer and repositories keeps identity provisioning and registry retention under the operator's control.

## Packaging and verification

The build uses a shared single-architecture Debian Bookworm container with CPython 3.11 and the AWS Runtime Interface Client. Public Linux x86-64 CPython 3.11 wheel metadata confirms OR-Tools 9.15.6755 and NumPy 2.4.6 target glibc 2.27 or newer, pandas 3.1.2 targets glibc 2.24 or newer, and Pydantic Core 2.41.5 targets glibc 2.17 or newer. The AWS-managed Python 3.11 image uses Amazon Linux 2 with an older glibc than the pinned OR-Tools wheel requires. The Bookworm image supplies a compatible libc, and the Dockerfile runs imports, a native CP-SAT solve, a native RoutingModel solve, and a dependency check at build time. [OR-Tools wheels](https://pypi.org/project/ortools/9.15.6755/) · [NumPy wheels](https://pypi.org/project/numpy/2.4.6/) · [pandas wheels](https://pypi.org/project/pandas/3.1.2/) · [Pydantic Core wheels](https://pypi.org/project/pydantic-core/2.41.5/) · [Lambda Python images](https://docs.aws.amazon.com/lambda/latest/dg/python-image.html)

The published compressed wheels for those four packages total about 61.2 MB. Lambda accepts direct ZIP uploads up to 50 MB compressed, ZIP deployments through S3 subject to 250 MB uncompressed, and container images up to 10 GB uncompressed. The Bookworm container addresses libc compatibility and leaves space for the native stack. The final local container measurements are recorded below. A ZIP deployment artifact has not been built or measured. [Lambda packaging quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html)

On the resumed Windows run, SAM CLI 1.175.0 passed `sam validate --lint --template-file infra/template.json` with exit code 0. The restricted session denied per-user metadata writes and Docker access. A subsequent manual PowerShell run built the Linux integration image, passed all four container integration tests in 5.62 seconds, and exited 0 against DynamoDB Local 2.6.1. The run reported **611,746,710 bytes uncompressed** and **148,754,770 bytes for the compressed Docker archive**. The image is within Lambda's 10 GB uncompressed container quota. The Docker archive measurement does not establish the size of a ZIP deployment or registry-layer storage.

The native dependency build check was cached during the manual run. The integration tests exercised the worker through the installed solver in the Linux test container. The supplied results do not establish a fresh standalone native smoke run, a separate successful SAM build, or testing of a deployed AWS stack.

Run these commands in normal PowerShell outside the restricted session, with Docker in Linux container mode. Use `.venv/bin/python` on Linux. The build command emits Docker's uncompressed image size and the compressed Docker-save archive size in `test-results/p8/sizes.json`. The latter is an archive measurement and can differ from registry-layer storage. Integration attaches the test container to the DynamoDB Local container's network namespace so it can use loopback and fake credentials. [Local verification script](../scripts/aws.py)

```powershell
Set-Location 'C:\Users\nallu\Downloads\WinterGrid'
$env:PATH = "C:\Program Files\Amazon\AWSSAMCLI\bin;$env:PATH"
$env:SAM_CLI_TELEMETRY = '0'
docker info --format '{{.OSType}}/{{.Architecture}}'
.\.venv\Scripts\python.exe scripts/aws.py validate
.\.venv\Scripts\python.exe scripts/aws.py sam-build
.\.venv\Scripts\python.exe scripts/aws.py build
Get-Content test-results/p8/sizes.json
docker compose up -d dynamodb
.\.venv\Scripts\python.exe scripts/aws.py integration
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
$base = Join-Path (Get-Location) ('test-results/p8-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q --basetemp $base
```

The resumed run used Windows and Python 3.11.9. The local structural check verified references across 29 template resources. The Lambda handler integration used real DynamoDB Local and injected API Gateway contexts and EventBridge payloads. It verified HTTP 202 before optimization, recovery from publish failure, duplicate event replay, stale versions, interruption before and after plan publication, operation retry exhaustion, and inventory reconciliation. Live AWS JWT verification and EventBridge delivery were outside local verification. Pytest passed **223 tests in 55.85 s with zero skips** and three SWIG deprecation warnings. Ruff, pip check, Vitest 3/3, and the frontend production build passed.

## Estimated cost

Illustrative monthly US East (N. Virginia) public list rates before free tier and tax. Assume 10,000 API requests at 0.2 s and 1 GB, 100 jobs at 2 s and 2 GB, 43,200 recovery ticks at 0.1 s and 0.5 GB, 1,000 custom bus events, 1 million DynamoDB read units and 100,000 write units including transactions and index traffic, 1 GB DynamoDB storage, 0.1 GB log ingestion, 0.05 GB archived logs, and 0.5 GB ECR image storage. Verify regional prices before deployment.

| Component | Approximate monthly cost |
| --- | ---: |
| Lambda requests and compute across all three handlers | $0.09 |
| HTTP API requests and custom EventBridge events | $0.01 |
| DynamoDB reads, writes, storage and estimated point-in-time recovery | $0.64 |
| CloudWatch eight standard metric alarms, two custom metrics, and logs | $1.45 |
| ECR storage | $0.05 |
| Estimated total | **$2.24** |

The total assumes negligible dead-letter traffic. It excludes egress, Amplify, an external identity provider, SNS notifications, and optional storage or tracing services. Alarm charges accrue with low traffic. Estimate Amplify separately using the expected build minutes, stored content and data served. [Lambda](https://aws.amazon.com/lambda/pricing/) · [API Gateway](https://aws.amazon.com/api-gateway/pricing/) · [EventBridge](https://aws.amazon.com/eventbridge/pricing/) · [DynamoDB](https://aws.amazon.com/dynamodb/pricing/) · [CloudWatch](https://aws.amazon.com/cloudwatch/pricing/) · [ECR](https://aws.amazon.com/ecr/pricing/) · [SQS](https://aws.amazon.com/sqs/pricing/) · [Amplify](https://aws.amazon.com/amplify/pricing/)

## Deployment readiness and rollback

- [x] Run SAM template validation and lint.
- [x] Build the Linux integration image, record artifact sizes, and verify the Lambda handlers against DynamoDB Local.
- [ ] Before deployment, confirm a fresh native smoke run and SAM build and retain the deployable image digest.
- [ ] Select an AWS account, region, and scoped deployer and service roles. Configure pre-existing ECR destinations in a local SAM config using `image_repositories` for `Api`, `Worker`, and `Recovery`. Supply `JwtIssuer`, `JwtAudience`, `JwtScope`, explicit `CorsOrigins`, and a monitored `AlarmTopicArn` in the deploy config. Review the change set before execution.
- [ ] Configure admin-managed OIDC claims. Verify unauthenticated rejection, role and subject restrictions, and CORS from the actual Amplify origin. Set Amplify's `VITE_API_BASE_URL` to the stack's `ApiBaseUrl` output. This is a public frontend value.
- [ ] Seed one dedicated synthetic table with the operator command, or provision an approved fixture before opening traffic. Check readiness, job polling, recovery, failure queue alarms, and inventory conservation on the deployed stack after separate authorization.

The deployment and teardown commands in `scripts/aws.py` require `--execute`, a named profile, an expected 12-digit account, a region, and an explicit stack. Deploy also requires `--template` (use the SAM-built template) and `--config` (the operator's SAM config file). It asks for change-set review. `seed-demo` uses the same account guard and an optional `--seed`. It requires the backend environment and uses the actual stack's table output. `teardown` invokes SAM deletion interactively. The operations table is retained and continues to incur storage charges.

Example structure for the operator's local SAM config. Replace the illustrative identity, origins and registry URIs with the authorized environment's values.

```toml
version = 0.1

[default.deploy.parameters]
image_repositories = [
  "Api=123456789012.dkr.ecr.us-east-1.amazonaws.com/wintergrid-api",
  "Worker=123456789012.dkr.ecr.us-east-1.amazonaws.com/wintergrid-worker",
  "Recovery=123456789012.dkr.ecr.us-east-1.amazonaws.com/wintergrid-recovery",
]
parameter_overrides = "JwtIssuer=https://identity.example JwtAudience=wintergrid JwtScope=wintergrid/access CorsOrigins=https://wintergrid.example"
```

Before upgrading, record the current template, parameters, image digests and DynamoDB recovery point. On a bad release, pause the dispatch and recovery rules and stop incoming mutations before changing code versions. Review running jobs and their leases. Reapply the previous known-good template with pinned image digests and confirm compatibility with outstanding operation records. Keep the same table when rolling back compatible code. If data recovery is needed, restore PITR to a distinct table and reconcile P5/P6 records before an operator cuts traffic over. Retain and inspect DLQ messages, then re-enable rules and replay by operation ID once the rollback is verified.

## P15 deployment checklist and pilot estimate

P15 awaits separate authorization. These checks describe the proposed rollout.

- [x] Build, locally test and scan the final Linux runtime and SAM candidate. Record both image identities and the reported Python and npm audit results. [Final verification](SECURITY.md#p14-final-predeployment-evidence)
- [ ] Approve the container's residual findings for the time-limited synthetic pilot. Confirm the local candidate still matches the recorded image identity immediately before ECR upload.
- [ ] Choose an account and region. Verify the authorized account, required deployer permissions, ECR destinations, log retention, SNS subscriber and cost alert thresholds. Confirm regional rates and approve the estimate before provisioning.
- [ ] Configure the Cognito issuer, API audience, API scope, and administrator-managed coordinator, shelter and volunteer groups. Confirm the hosted origin exactly matches `CorsOrigins` and set only the public `VITE_API_BASE_URL` in Amplify. Keep demo authentication and external provider calls disabled for the initial synthetic rollout.
- [ ] Review the SAM change set before execution. Record the prior artifact and recovery point or the initial baseline for a new stack. Hold public traffic until validation passes. Use the existing [rollback procedure](#deployment-readiness-and-rollback) if a release fails.
- [ ] Seed a dedicated synthetic fixture. From the actual hosted origin, verify JWT and CORS enforcement, all three role scopes, operation submission and polling, one controlled recovery, and end-to-end custody and inventory reconciliation. Confirm EventBridge delivery, worker retries, DLQ visibility and alarm notification with authorized synthetic checks.

After approval, use the [P15 PowerShell runbook](P15_DEPLOYMENT.md) for account checks, spend alerts, restricted hosting, digest-pinned deployment, smoke tests and teardown.

For a small **US East (N. Virginia)** pilot, carry forward the **$2.24/month** stack estimate above. At Amplify Hosting list rates, 20 standard build minutes, 0.1 GB stored and 1 GB served add about **$0.35/month**. For 20 direct Cognito Essentials users, budget another **$0.30/month** if all 20 MAUs are billable at $0.015. That totals approximately **$2.89/month** under these assumptions, before eligible allowances, tax, API egress, SMS/email, domains and any extra monitoring or security services. Verify the account's hosting offer, identity tier and regional prices before approval. ECR cost depends on stored layers across repositories and retained releases. The local Docker archive size is not its billing unit. [Amplify Hosting rates](https://aws.amazon.com/amplify/amplifyhosting/) · [Cognito rates](https://aws.amazon.com/cognito/pricing/) · [AWS Pricing Calculator](https://calculator.aws/)

The reviewed runbook uses a locally built ZIP upload and Cognito Lite. With the same baseline traffic, budget $0.15 for Amplify Hosting, $0.11 for 20 Cognito Lite users at the first paid rate before allowances, and $0.09 for 1 GB of API egress before allowances. SNS email and SQS use at pilot volumes add less than $0.01. The resulting estimate is **about $2.60 gross per 30 days**, with **$3** as the planning allowance. Using seven days of recurring storage, alarms and scheduled execution and allowing the full month's interactive traffic during that week gives a rounded **$1.10 gross** pilot estimate, including the initial deployment and smoke requests. The existing Free plan and owner-confirmed credit applicability are the basis for an expected **₹0 out of pocket**, subject to verifying the account's remaining allowances and final configuration. The estimate excludes prospective activity rewards. [Amplify Hosting](https://aws.amazon.com/amplify/amplifyhosting/) · [Cognito](https://aws.amazon.com/cognito/pricing/) · [API Gateway](https://aws.amazon.com/api-gateway/pricing/) · [SNS](https://aws.amazon.com/sns/pricing/) · [SQS](https://aws.amazon.com/sqs/pricing/)

The proposed $5 monthly gross alert uses cost tracking with credits and refunds excluded, actual thresholds at 50%, 80% and 100%, and a forecast alert if AWS has enough history. Budget monitoring and notifications are free. Alerts can lag and cannot enforce a spend cap. Keep seven-day log retention, one reserved slot each for Worker and Recovery, on-demand DynamoDB and a lifecycle policy that retains the approved ECR image. Verify the account has at least 102 unreserved Lambda slots before applying the two reservations. After approved teardown and billing settlement, the expected recurring project cost is $0 once all separately retained resources are removed. A retained 1 GB DynamoDB ledger with point-in-time recovery can accrue up to $0.45/month gross before allowances. [Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/) · [Lambda concurrency](https://docs.aws.amazon.com/lambda/latest/dg/configuration-concurrency.html) · [DynamoDB pricing](https://aws.amazon.com/dynamodb/pricing/)

### Final local Lambda release checks

Run from the repository root in ordinary PowerShell with Docker Desktop in Linux mode, the pinned `.wheelhouse/linux-amd64` populated, and SAM CLI and Trivy on PATH. The [wheelhouse instructions](#complete-and-verify-the-synchronized-linux-wheelhouse) cover the application, and the [bootstrap command](#final-container-security-rebuild-and-scan) restores the hash-pinned toolchain wheels. The final release commands use a fresh output directory and a distinct local image tag.

```powershell
$ErrorActionPreference = 'Stop'
$env:SAM_CLI_TELEMETRY = '0'
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
$release = 'test-results/predeploy-lambda-' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $release | Out-Null
$image = 'wintergrid-lambda:predeploy'
& $python scripts/aws.py validate
if ($LASTEXITCODE) { throw 'SAM validation failed' }
$env:DOCKER_DEFAULT_PLATFORM = 'linux/amd64'
& $python scripts/aws.py sam-build --build-dir "$release/sam"
if ($LASTEXITCODE) { throw 'SAM image build failed' }
docker build --no-cache --platform linux/amd64 --target lambda --file infra/Dockerfile --tag $image .
if ($LASTEXITCODE) { throw 'Final Lambda image build failed' }
docker image inspect $image --format '{{json .}}' | Set-Content -Encoding utf8 "$release/image.json"
if ($LASTEXITCODE) { throw 'Image inspection failed' }
docker run --rm --platform linux/amd64 --entrypoint python $image -m wintergrid.cloud.native
if ($LASTEXITCODE) { throw 'Native smoke failed' }
docker run --rm --platform linux/amd64 --entrypoint python $image -m pip check
if ($LASTEXITCODE) { throw 'Runtime pip check failed' }
docker run --rm --platform linux/amd64 --entrypoint python $image -c "from importlib.util import find_spec; assert all(find_spec(name) is None for name in ('pytest', 'ruff', 'pygments'))"
if ($LASTEXITCODE) { throw 'Runtime dependency isolation failed' }

docker compose up -d dynamodb
if ($LASTEXITCODE) { throw 'DynamoDB Local failed to start' }
& $python scripts/aws.py integration --log-file "$release/integration.log"
if ($LASTEXITCODE) { throw 'Linux integration build or tests failed' }

trivy image --download-db-only
if ($LASTEXITCODE) { throw 'Trivy database update failed' }
trivy image --skip-db-update --image-src docker --scanners vuln --pkg-types os,library --format json --output "$release/vulnerabilities.json" $image
if ($LASTEXITCODE) { throw 'Final image scan failed' }
& $python scripts/compare_container_scans.py "$release/vulnerabilities.json" --output "$release/security-summary.json"
if ($LASTEXITCODE) { throw 'Scan summary failed' }
$candidate = 'api:python311-amd64'
docker run --rm --platform linux/amd64 --entrypoint python $candidate -m wintergrid.cloud.native
if ($LASTEXITCODE) { throw 'SAM candidate native smoke failed' }
docker run --rm --platform linux/amd64 --entrypoint python $candidate -m pip check
if ($LASTEXITCODE) { throw 'SAM candidate pip check failed' }
trivy image --skip-db-update --image-src docker --scanners vuln --pkg-types os,library --format json --output "$release/vulnerabilities-sam.json" $candidate
if ($LASTEXITCODE) { throw 'SAM candidate scan failed' }
& $python scripts/compare_container_scans.py "$release/vulnerabilities.json" "$release/vulnerabilities-sam.json" --output "$release/sam-security-comparison.json"
if ($LASTEXITCODE) { throw 'SAM candidate comparison failed' }
```

The SAM wrapper selects BuildKit explicitly because the Dockerfile requires `RUN --mount` and per-step networking. Integration log capture combines Docker stdout and stderr inside Python and forwards them to the console. PowerShell checks each native exit code directly. A successful Trivy command records findings for review. Check the zero-skip integration result, compare all scan severities and retain the exact image identities for approval. [SAM BuildKit guidance](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/serverless-sam-cli-using-build.html)

## P14 Linux and AWS verification

Local template structure and IAM checks passed for 29 resources. The SAM CLI emitted a valid-template verdict. Its exit status varied across repeated runs when it tried to access restricted per-user metadata. The SAM installation's bundled CloudFormation linter was invoked directly against `infra/template.json` and exited 0. The Windows Lambda handler and recovery integration ran against real DynamoDB Local. On Windows, imports confirmed OR-Tools 9.15.6755, NumPy 2.4.6, pandas 3.1.2, and pydantic-core 2.41.5.

During the earlier P14 sandbox run, Docker Desktop's named pipe and buildx data directory denied access. SAM build reached image construction and exited without producing an image. The [December 18 follow-up](#december-18-runtime-and-offline-integration-verification) records the successful manual runtime build and the integration rerun. To repeat the full sequence in ordinary PowerShell:

```powershell
docker compose up -d dynamodb
.\.venv\Scripts\python.exe scripts/aws.py validate
.\.venv\Scripts\python.exe scripts/aws.py sam-build
.\.venv\Scripts\python.exe scripts/aws.py build
.\.venv\Scripts\python.exe scripts/aws.py integration
Get-Content test-results/lambda/sizes.json
```

The build command validates Linux amd64, checks the installed native libraries in the image, and records compressed and uncompressed sizes. The integration command runs the current cloud-handler tests in a container on DynamoDB Local's network namespace. These commands start local containers and require no real AWS credentials. [Security readiness](SECURITY.md) · [Reliability verification](RELIABILITY.md)

### Linux build verification after dependency remediation

From the repository root on a Linux host with Python 3.11, Docker with Compose, and SAM CLI available:

```bash
set -e
if [ ! -x .venv/bin/python ]; then python3.11 -m venv .venv; fi
docker compose up -d dynamodb
.venv/bin/python scripts/aws.py validate
.venv/bin/python scripts/aws.py sam-build
.venv/bin/python scripts/aws.py build
.venv/bin/python scripts/aws.py integration
cat test-results/lambda/sizes.json
```

The wrapper targets Linux amd64 and checks native dependencies in the rebuilt image. The size JSON records the image ID and its compressed and uncompressed sizes. The [PowerShell equivalent](#p14-linux-and-aws-verification) also builds Linux amd64. The manually verified P14 runtime image is recorded below.

### Complete and verify the synchronized Linux wheelhouse

Both CPython 3.11 x86-64 wheelhouses have resolved their pinned sets offline. The Windows wheelhouse covers development and solver dependencies. The Linux wheelhouse covers both the Lambda runtime and integration requirements. The directories remain Git-ignored and can be repopulated independently.

From the repository root on a Linux x86-64 host, use the image's Python version and base distribution to populate the Linux cache:

```bash
set -e
mkdir -p .wheelhouse/linux-amd64
docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$(pwd),target=/workspace" --workdir /workspace \
  python:3.11-slim-bookworm python -m pip download \
  --no-cache-dir --only-binary=:all: --dest .wheelhouse/linux-amd64 \
  -r infra/requirements-lambda.txt -r backend/requirements-dev.txt

docker run --rm --platform linux/amd64 \
  --mount "type=bind,source=$(pwd),target=/workspace,readonly" --workdir /workspace \
  python:3.11-slim-bookworm python -m pip install \
  --dry-run --ignore-installed --no-index --only-binary=:all: \
  --find-links .wheelhouse/linux-amd64 \
  -r infra/requirements-lambda.txt -r backend/requirements-dev.txt
```

### December 18 runtime and offline integration verification

The manual Linux wheelhouse download and offline resolution passed. The manual Lambda runtime build reported **613,710,374 bytes uncompressed** and **149,081,807 bytes compressed**. Native CP-SAT returned `OPTIMAL` and the routing smoke passed. The original integration build failed while its development-dependency install waited on `files.pythonhosted.org`.

The integration target uses the repository-root Docker context and mounts `.wheelhouse/linux-amd64` read-only for its install step. The Docker ignore rules allow the Linux wheel files. Windows wheels and other files in the wheelhouse remain excluded. The integration step disables networking, uses pip's `--no-index` with `--find-links=/wheelhouse`, requires wheels, and runs `pip check`. The mount lasts only for the install step. The Lambda target still inherits from the runtime stage, with the same runtime dependency install and native checks. A cold build can still need registry access for the base image and shared runtime stage. [Docker bind mounts and per-step networking](https://docs.docker.com/reference/dockerfile/#run)

This session resolved the runtime and development requirements offline from the Linux wheelhouse using CPython 3.11 Linux x86-64 target tags on the Windows host. Ruff and pip check passed. Docker engine and buildx permissions blocked the amended image build and container test run. The Windows host run of the same test file reported 16 passed and four setup errors because DynamoDB Local was unreachable at `127.0.0.1:8000`. Docker permissions also prevented starting the emulator. To finish integration verification from ordinary PowerShell with the existing runtime build cache and DynamoDB Local available:

```powershell
docker compose up -d dynamodb
if ($LASTEXITCODE) { throw 'DynamoDB Local failed to start' }
./.venv/Scripts/python.exe scripts/aws.py integration
if ($LASTEXITCODE) { throw 'Linux integration build or container tests failed' }
docker run --rm --platform linux/amd64 --entrypoint python wintergrid-lambda:local -c "from importlib.util import find_spec; assert find_spec('pytest') is None; assert find_spec('ruff') is None"
if ($LASTEXITCODE) { throw 'Lambda image dependency isolation check failed' }
```

The integration wrapper rebuilds the test image and runs `backend/tests/test_cloud.py` on the DynamoDB Local network namespace. Confirm that the install output refers to `/wheelhouse` and that the test summary has zero skips. On Linux, use `.venv/bin/python scripts/aws.py integration` after `docker compose up -d dynamodb`. Audit the resulting runtime image and retain its digest before a release decision.

### Final container security rebuild and scan

The runtime starts from Docker Official Python **3.11.18 slim Bookworm**, using the Linux amd64 manifest digest `sha256:0f6686ddd2ccdb042d2b5b15f1cc6f015b2fdf5dc159fcccd9d4ad9d70904898`. Record the Dockerfile, the Debian security minimums, the hash-pinned bootstrap requirements, the Lambda requirements, and the exact Linux wheelhouse alongside a measured image. The image's `/usr/share/wintergrid/build/` directory stores signed APT index hashes, installed Debian package versions, and pip reports for the bootstrap and runtime wheels. Debian repositories are live. Compare those recorded inputs when reproducing a particular build. A cold build needs registry and Debian mirror access. Python runtime and integration dependency installation both run offline. [Official Python base manifest](https://hub.docker.com/layers/library/python/3.11.18-slim-bookworm/images/sha256-0f6686ddd2ccdb042d2b5b15f1cc6f015b2fdf5dc159fcccd9d4ad9d70904898)

Run the following in ordinary PowerShell to repeat the paired scan. The baseline scan file remains intact. Use the recorded baseline image in Docker or restore it from a separately retained baseline archive. The current `wintergrid-linux-amd64.tar.gz` contains the rebuilt image. A fresh Trivy database is downloaded once and reused for the paired scans. Both scans include every severity and unfixed advisories. [Trivy database management](https://trivy.dev/docs/latest/configuration/db/) · [Trivy image CLI](https://trivy.dev/docs/latest/guide/references/configuration/cli/trivy_image/)

```powershell
$artifacts = 'test-results/lambda'
$beforeId = (Get-Content -Raw "$artifacts/vulnerabilities.json" | ConvertFrom-Json).Metadata.ImageID
docker image inspect $beforeId | Out-Null
if ($LASTEXITCODE) {
    throw "Load the separately retained baseline archive for $beforeId before repeating the paired scan"
}
docker image tag $beforeId wintergrid-lambda:p14-baseline
if ($LASTEXITCODE) { throw 'Baseline image does not match the recorded scan' }
trivy image --download-db-only
if ($LASTEXITCODE) { throw 'Trivy database download failed' }
trivy image --skip-db-update --image-src docker --scanners vuln --pkg-types os,library --format json --output "$artifacts/vulnerabilities-before-rescan.json" wintergrid-lambda:p14-baseline
if ($LASTEXITCODE) { throw 'Baseline rescan failed' }

./.venv/Scripts/python.exe -m pip download --only-binary=:all: --require-hashes --dest .wheelhouse/linux-amd64 -r infra/requirements-bootstrap.txt
if ($LASTEXITCODE) { throw 'Hash-verified bootstrap wheel download failed' }
./.venv/Scripts/python.exe scripts/aws.py build --no-cache
if ($LASTEXITCODE) { throw 'Linux Lambda build or native smoke failed' }

docker run --rm --platform linux/amd64 --entrypoint python wintergrid-lambda:local -m pip check
if ($LASTEXITCODE) { throw 'Runtime pip check failed' }
docker run --rm --platform linux/amd64 --entrypoint python wintergrid-lambda:local -c "from importlib.metadata import version; from importlib.util import find_spec; assert version('pip') == '26.3.1'; assert version('setuptools') == '84.2.1'; assert all(find_spec(name) is None for name in ('pytest', 'ruff', 'pygments'))"
if ($LASTEXITCODE) { throw 'Runtime version or isolation check failed' }
$inspection = docker create --platform linux/amd64 wintergrid-lambda:local
if ($LASTEXITCODE) { throw 'Runtime manifest container creation failed' }
try {
    docker cp "${inspection}:/usr/share/wintergrid/build" "$artifacts/p14-runtime-build-inputs"
    if ($LASTEXITCODE) { throw 'Build input collection failed' }
} finally {
    docker rm $inspection | Out-Null
}

trivy image --skip-db-update --image-src docker --scanners vuln --pkg-types os,library --format json --output "$artifacts/vulnerabilities-after.json" wintergrid-lambda:local
if ($LASTEXITCODE) { throw 'After scan failed' }
./.venv/Scripts/python.exe scripts/compare_container_scans.py "$artifacts/vulnerabilities-before-rescan.json" "$artifacts/vulnerabilities-after.json" --output "$artifacts/security-comparison.json"
if ($LASTEXITCODE) { throw 'Scan comparison failed' }

docker compose up -d dynamodb
if ($LASTEXITCODE) { throw 'DynamoDB Local failed to start' }
./.venv/Scripts/python.exe scripts/aws.py integration
if ($LASTEXITCODE) { throw 'Linux integration build or tests failed' }
```

#### Verified local result

The December 18 manual PowerShell run built the hardened Linux amd64 runtime and tested the matching integration target against DynamoDB Local. Native CP-SAT returned `OPTIMAL`, RoutingModel smoke and runtime `pip check` passed, and pytest, Ruff and Pygments were absent from the runtime. All **20 integration tests passed in 6.62 seconds**. This supersedes the preceding image's 15.32-second integration result.

The rebuilt image measured **683,071,186 bytes uncompressed** and **165,531,160 bytes** as a compressed Docker archive. The uncompressed measurement is within Lambda's 10 GB container quota. The Docker archive size measures neither a ZIP deployment nor registry storage or transfer. The inspected archive matches the OCI index `sha256:8f63794eb66a08c776a1059ad46abcc458180edfce6c549103f3966283551916` in the Trivy after scan and `sizes.json`. Its Linux amd64 runtime manifest is `sha256:11c944372e803be0672c76d77c917435f7e129920b1dd5f13b529649bda11a85`. Retain the manifests and pip reports in `test-results/lambda/p14-runtime-build-inputs/` with the raw scan reports. AWS image upload and deployment remain unverified. [Lambda packaging quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html) · [Scan comparison and applicability](SECURITY.md#p14-final-container-security-review)
