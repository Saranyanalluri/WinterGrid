# Security and production readiness

P14 verifies the local security boundary and records the production checks that still depend on the runtime environment. No AWS resources were provisioned.

## Cognito access tokens

API Gateway's native HTTP API JWT authorizer verifies the signed token against the configured Cognito user-pool issuer and validates audience, time claims and the OAuth scope. The Lambda adapter consumes only the authorizer context, requires `token_use=access`, checks issuer and `aud` (or `client_id` when `aud` is absent), validates `exp`, `iat` and optional `nbf`, and requires the configured scope again. It does not decode a caller-supplied JWT to grant an identity. Direct invocations of the API Lambda must remain restricted because the adapter trusts the authorizer context. [API Gateway JWT authorizer](https://docs.aws.amazon.com/apigateway/latest/developerguide/http-api-jwt-authorizer.html) · [Cognito JWT validation](https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-tokens-verifying-a-jwt.html)

Set `JwtIssuer` to the Cognito user-pool URL. Set `JwtAudience` to the expected app client ID, or resource audience for access tokens that include `aud`. The default `JwtScope` is `wintergrid/access`. Issue tokens through an OAuth flow that grants that scope. Bind users using Cognito administrator-managed groups, with one WinterGrid grant per identity.

| Group | Backend principal |
| --- | --- |
| `wintergrid-coordinator` | Coordinator, bound to the Cognito subject UUID |
| `wintergrid-shelter-<shelter-id>` | Shelter, bound to the named WinterGrid shelter |
| `wintergrid-volunteer-<volunteer-id>` | Volunteer, bound to the named WinterGrid volunteer |

Invalid or ambiguous groups fail closed. Preserve group claim array semantics at the gateway. The backend also accepts a single plain or bracketed group string and JSON arrays. Confirm the gateway's actual serialized claim format in the approved cloud environment. Group membership avoids requiring a paid access-token customization trigger. Review administrative group membership and set a short access-token lifetime as gateway authorization uses the claims already issued in the token. User-supplied role headers and frontend role hints confer no authority. The frontend uses Cognito groups for navigation hints. [Cognito group membership](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-user-groups.html)

Cloud application creation rejects enabled demo auth and removes public interactive API docs. The OpenAPI contract remains in `docs/openapi.json`. Every mutation is authorized in the backend. Entity-scoped denials use HTTP 404 to avoid confirming another user's resources. Gateway signature validation and hosted group issuance were inspected in the template and AWS documentation. Local tests exercise the adapter with fixture authorizer contexts and a real DynamoDB Local table.

## Request boundaries and logging

Production CORS permits explicitly configured HTTPS origins, GET and POST, and the listed request headers. HTTP origins are limited to loopback in local mode. Browser credential forwarding via cookies is disabled. API Gateway throttles routes at 30 requests/s with a burst setting of 60. The gateway limit is a shared, best-effort throttle. Provider refreshes have independent DynamoDB-enforced permits and cooldowns. [SAM HTTP API route settings](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-resource-httpapi.html)

The application limits bodies to 64 KiB and query strings to 4 KiB, accepts JSON for nonempty write bodies, rejects duplicate or overlarge authorization headers and invalid Host syntax, and disables slash redirects. Typed schemas and expected versions protect application commands. The HTTP access record has a server-generated request ID, HTTP status and elapsed time. Credentials, client correlation values, raw routes, query strings, payloads and subjects are excluded from logs. The client correlation value is echoed in responses after syntax validation. Gateway access records use a route template and request ID. Worker failures retain retry semantics with a fixed error message for storage failures. The DynamoDB audit is a separate access-controlled operational record.

## IAM review

- API Lambda can read and conditionally write the application table and scan for authorized views. It can publish only the WinterGrid operation event source and detail type to the named bus.
- Worker Lambda can read and conditionally write the application table. It has access to the specific failure queue for async failures. It has no HTTP integration.
- Recovery Lambda queries only the operation-due index, publishes the restricted event type and uses its configured failure queue. EventBridge invoke permissions and queue publication are scoped to the configured rules. Execution roles write to their own log groups. The deployed roles should remain separate from administrator and direct-invocation permissions.
- The single DynamoDB table has several record types, so application roles with table permissions still require backend role and entity checks. The gateway and Lambda template were reviewed locally. No cloud IAM simulation or deployed policy test was run.

## Scans and dependency remediation

Run `./.venv/Scripts/python.exe scripts/security_scan.py --history` on Windows to scan common credential patterns in working files and local Git history. The earlier P14 scan found zero matches across 167 working files and 73 history blobs.

The resumed session matched the Python requirements to the installed FastAPI **0.168.2**, Starlette **1.10.0**, OpenTelemetry API **1.46.2**, idna **3.22**, Pytest **9.2.0**, and Pygments **2.21.0**. The Lambda image reads the same API and solver requirements. It adds its runtime client and support packages in `infra/requirements-lambda.txt`. Audit tooling stays outside the application pins. Python 3.11 installations consume `colorama` only on Windows through the existing marker. The frontend manifest and npm lock agree on Vite **8.4.4**, Vitest **4.1.12**, and Rolldown **1.5.1**. The lock retains optional native packages for both Windows and Linux. [FastAPI package metadata](https://pypi.org/pypi/fastapi/0.168.2/json) · [Starlette package metadata](https://pypi.org/project/starlette/1.10.0/) · [Vite release notes](https://github.com/vitejs/vite/releases/tag/v8.4.4)

| Previously recorded issue | Status on the synchronized stack |
| --- | --- |
| Vite CVE-2026-140097, critical | Vite 8.4.4 with Rolldown 1.5.1 is beyond the affected ranges. The manual npm audit reported zero vulnerabilities. [Vite maintainer advisory](https://github.com/vitejs/vite/security/advisories/GHSA-p4f5-76q4-ffq7) |
| FastAPI GHSA-f56c-v883-vx8r, high | FastAPI 0.168.2 is above the patched floor of 0.163.2. [FastAPI maintainer advisory](https://github.com/fastapi/fastapi/security/advisories/GHSA-f56c-v883-vx8r) |
| Starlette advisories, high through low | Starlette 1.10.0 is past the last patched floor reviewed in P14, 1.3.1. [Starlette maintainer advisories](https://github.com/Kludex/starlette/security/advisories) |
| Pygments CVE-2026-4539, low | Pygments 2.21.0 is above the patched floor of 2.20.0. [Pygments advisory](https://github.com/advisories/GHSA-5239-wwwm-4pmq) |
| Earlier pip and setuptools toolchain advisories, moderate and high | The working virtual environment has pip 26.3.1 and setuptools 84.2.1, beyond the reviewed affected ranges. The Linux image needs a separate inventory and scan. [pip advisory](https://github.com/advisories/GHSA-wf93-45jw-7689) · [setuptools advisory](https://github.com/advisories/GHSA-5rjg-fvgr-3xxf) |

The manual Windows frontend verification reported a 460 ms production build, zero findings from `npm audit`, and an operational Rolldown binding. An offline `npm ci` in a separate directory using the installed cache passed with warnings from the optional Tailwind WASI subtree. Earlier audit attempts from the restricted session could not reach the registries. The final manual Python and npm audits reported zero known vulnerabilities for the audited dependencies. The [container scans](#p14-final-predeployment-evidence) cover a separate inventory and retain their reported findings.

### Manual PowerShell remediation

The repository now contains the patched pins. From the project root, reproduce the Windows installations with Python 3.11 and a supported Node version. The local Windows Python wheelhouse uses cached wheel bytes, and the clean install does not reuse the existing virtual environment. If starting from a fresh checkout with network access, populate the wheelhouse first.

```powershell
$python = (Resolve-Path '.venv/Scripts/python.exe').Path
& $python -m pip download --only-binary=:all: --dest .wheelhouse/windows-amd64 -r backend/requirements-dev.txt -r backend/requirements-optimization.txt
if ($LASTEXITCODE) { throw 'Windows wheelhouse population failed' }
npm.cmd --prefix frontend ci
if ($LASTEXITCODE) { throw 'Frontend install from the lockfile failed' }
```

To test a clean offline Python install with the completed wheelhouse:

```powershell
$python = (Resolve-Path '.venv/Scripts/python.exe').Path
$offline = 'test-results/p14-windows-offline-' + [guid]::NewGuid().ToString('N')
& $python -m venv $offline
if ($LASTEXITCODE) { throw 'Virtual environment creation failed' }
$offlinePython = Join-Path $offline 'Scripts/python.exe'
& $offlinePython -m pip install --no-index --only-binary=:all: --find-links .wheelhouse/windows-amd64 -r backend/requirements-dev.txt -r backend/requirements-optimization.txt
if ($LASTEXITCODE) { throw 'Offline wheelhouse install failed' }
& $offlinePython -m pip check
```

Run both audits against the pinned stack from a shell with registry access. Install the auditor separately if it is unavailable in the working environment.

```powershell
$python = (Resolve-Path '.venv/Scripts/python.exe').Path
$sitePackages = & $python -c "import sysconfig; print(sysconfig.get_path('purelib'))"
$auditEnv = 'test-results/p14-audit-' + [guid]::NewGuid().ToString('N')
& $python -m venv $auditEnv
if ($LASTEXITCODE) { throw 'Audit environment creation failed' }
$auditPython = Join-Path $auditEnv 'Scripts/python.exe'
& $auditPython -m pip install --only-binary=:all: 'pip-audit==2.10.1'
if ($LASTEXITCODE) { throw 'pip-audit installation failed' }
& $auditPython -m pip_audit --path $sitePackages --format json --output test-results/p14-python-audit.json
$pythonAuditExit = $LASTEXITCODE
npm.cmd --prefix frontend audit --include=dev --json | Set-Content test-results/p14-npm-audit.json -Encoding utf8
$npmAuditExit = $LASTEXITCODE
if ($pythonAuditExit -or $npmAuditExit) { throw 'Review both audit reports and registry errors' }
```

### Synchronized-stack regression

The regenerated OpenAPI contract and frontend types passed the build's consistency check. All **269 backend tests** passed in **83.00 seconds** with zero skips against DynamoDB Local. All **30 Vitest tests**, Ruff, pip check, and the production build passed. The current Vite build took **625 ms**. A fresh Windows Python environment installed all 37 pinned distributions offline, passed pip check, and imported FastAPI, Starlette and OR-Tools. Pytest reported upstream deprecations for Starlette's HTTPX test-client fallback, AnyIO's use of a Pytest compatibility alias, and three OR-Tools SWIG objects. The existing client continues to work on Python 3.11.

The December 18 manual Linux runtime build verified native CP-SAT and routing. The integration dependency step mounts only the Linux wheelhouse, uses the existing pins with `--no-index` and `--only-binary=:all:`, disables networking, and runs `pip check`. Development dependencies install only in the integration stage. The first run was followed by the final checks below. [Linux build and integration verification](AWS.md#december-18-runtime-and-offline-integration-verification)

## P14 final container security review

### Reviewed release candidate

At `b719952`, the scanned Linux amd64 SAM candidate is `sha256:5accef8e02366e744f80c6f68f348bf976c3a80bda84498b1cc3c190263f6405`. Docker reports a single OCI image manifest and 683,076,341 bytes. SAM validation, BuildKit build, native OR-Tools, dependency isolation, runtime `pip check`, and 20 Linux integration tests passed with zero skips. Raw results are under `test-results/predeploy-lambda-ee008eecac374fe28ea77bd3318d0e68`.

Trivy 0.77.0 reported 386 package-advisory rows on both images. Critical stayed at 2 and high rose from 76 to 78. The refreshed database added CVE-2026-154739 and CVE-2026-154740 (high) and CVE-2026-154741 and CVE-2026-154742 (medium) on `libsqlite3-0` 3.40.1-2+deb12u2, with no Bookworm fixes listed. Eight existing glibc and Kerberos rows moved from unknown to medium. No findings disappeared, and the two critical findings and three vendored setuptools rows with listed fixes remain. WinterGrid uses DynamoDB and has no SQLite query or database-file input path in the pilot. SQLite remains installed, so the residual risk must be accepted explicitly for the restricted synthetic pilot. [Debian SQLite advisories](https://security-tracker.debian.org/tracker/CVE-2026-154739) · [CVE-2026-154740](https://security-tracker.debian.org/tracker/CVE-2026-154740) · [CVE-2026-154741](https://security-tracker.debian.org/tracker/CVE-2026-154741) · [CVE-2026-154742](https://security-tracker.debian.org/tracker/CVE-2026-154742)

### Scan baseline and comparison

On December 18, 2026, manual Trivy **0.77.0** scans compared the baseline image `sha256:d838310fbb1bddc459d91682cb5d990ce7e70850ab8c758fe948e7a6e24742d9` with the rebuilt image `sha256:8f63794eb66a08c776a1059ad46abcc458180edfce6c549103f3966283551916`. Counts are package-advisory rows. A CVE can appear on several packages.

| Measure | Before | After |
| --- | ---: | --- |
| Total | 442 | 382 |
| Debian / Python | 432 / 10 | 379 / 3 |
| Critical / High / Medium / Low / Unknown | 2 / 95 / 196 / 130 / 19 | 2 / 76 / 166 / 119 / 19 |
| Fixed version listed | 63 (53 Debian, 10 Python) | 3 (all from pip's embedded SBOM) |

Recomputing `security-comparison.json` from `vulnerabilities-before-rescan.json` and `vulnerabilities-after.json` reproduced the saved comparison exactly. The original baseline scan `vulnerabilities.json` also reports the same totals. The paired reports show 63 rows absent from the rebuilt scan, 379 retained Debian rows with no fixed version listed by Trivy, and three newly reported rows. The saved Docker archive's OCI index digest matches the rebuilt scan and `sizes.json`. Raw reports and size evidence are under the Git-ignored `test-results/lambda/`. The scan included unfixed advisories and all severities.

### Setuptools findings and the SBOM warning

All three new rows identify `pkg:pypi/setuptools@70.3.0` as both PURL and BOM reference, with no package file path. The rebuilt archive contains `pip/_vendor/bom.cdx.json` with that exact component. Its SHA-256 is `5c78ac0296d2e95805bdad6b8dfbdaa292eab2506bf0e519f4a4c1a6fc4310e8`, matching the same file in the hash-pinned pip 26.3.1 wheel. The adjacent `vendor.txt` records the upstream version. Pip retains only the `pkg_resources` subset from that version. The archive's installed distribution metadata and bootstrap report confirm pip 26.3.1 and full setuptools 84.2.1. The inactive CPython `ensurepip/_bundled` wheels are pip 24.0 and setuptools 79.0.1. Those versions differ from the BOM reference, and the Lambda entrypoint runs `awslambdaric` directly. The archive's separate OCI attestation is SLSA build provenance. Trivy reads embedded SBOMs during image scans, so the reported third-party warning is consistent with the bundled pip SBOM. The warning text was supplied with the manual run and is absent from the JSON reports. [pip vendoring policy](https://pip.pypa.io/en/stable/development/vendoring-policy/) · [Trivy embedded SBOM detection](https://trivy.dev/docs/latest/guide/supply-chain/sbom/#sbom-detection-inside-targets)

| Advisory | Trivy severity / fixed version | Applicability to the Linux runtime |
| --- | --- | --- |
| CVE-2025-47273 | High / 78.1.1 | Affects `setuptools.package_index.PackageIndex.download`. Pip's vendored subset has no `package_index` module, and the full installed setuptools version is above the fix. [Maintainer advisory](https://github.com/pypa/setuptools/security/advisories/GHSA-5rjg-fvgr-3xxf) |
| CVE-2026-59890 | Medium / 83.0.0 | Affects source distribution creation on case-insensitive, Unicode-normalizing macOS filesystems. Pip's vendored subset has no sdist builder, and the Lambda runtime is Linux. [Maintainer advisory](https://github.com/pypa/setuptools/security/advisories/GHSA-h35f-9h28-mq5c) |
| GHSA-xmj3-9gf7-h52w | Low / 84.1.0 | Affects legacy setuptools wheel installation on Windows. Pip's vendored subset lacks that installer, and Lambda startup does no package installation. [Maintainer advisory](https://github.com/pypa/setuptools/security/advisories/GHSA-xmj3-9gf7-h52w) |

The inventory accurately identifies the origin of `pkg_resources` but overstates the scope of code shipped when it is matched to these full-setuptools advisories. The three rows stay in the unfiltered scan. Replacing the already patched full distribution would leave pip's vendored code unchanged. Preserve the upstream wheel and SBOM, and reassess the retained `pkg_resources` code for any advisory affecting that subset. If the image is repurposed to bootstrap Python environments, patch and audit the resulting toolchain before use.

### Changes and runtime applicability

- The build updates packages from signed Bookworm repositories and fails if an installed package misses a recorded security floor. The floors cover glibc, util-linux, PAM, Zstandard, shadow and zlib across 18 installed binary packages in the baseline. APT repository and package evidence is retained in the image. [glibc](https://security-tracker.debian.org/tracker/CVE-2026-136270) · [util-linux](https://security-tracker.debian.org/tracker/DLA-4976-1) · [PAM](https://security-tracker.debian.org/tracker/source-package/pam) · [Zstandard](https://security-tracker.debian.org/tracker/source-package/libzstd) · [shadow](https://security-tracker.debian.org/tracker/CVE-2026-150246) · [zlib](https://security-tracker.debian.org/tracker/CVE-2026-85091)
- The baseline Python findings include active pip 24.0 and setuptools 79.0.1. The new offline bootstrap pins pip **26.3.1** and setuptools **84.2.1** by published wheel hash. The recovered setuptools wheel contains **jaraco.context 6.1.0** and **wheel 0.46.3**, which address CVE-2026-23949 and CVE-2026-24049 in the vendored copies. The baseline reported both under `setuptools/_vendor`. Installing top-level copies would leave those copies untouched. The baseline archive also contains older, inactive CPython `ensurepip` seed wheels. They were left in place. Runtime code does not provision environments with `ensurepip`; seeding a disposable environment from that bundle would require patching its toolchain separately. [pip wheel metadata](https://pypi.org/pypi/pip/26.3.1/json) · [setuptools wheel metadata](https://pypi.org/pypi/setuptools/84.2.1/json) · [jaraco advisory](https://github.com/advisories/GHSA-58pv-8j8x-9vj2) · [wheel advisory](https://github.com/advisories/GHSA-8rrh-rw8j-w5fx)
- **CVE-2023-45853**, critical in Trivy, affects MiniZip. Debian records that Bookworm's zlib package does not build the affected MiniZip component. The baseline runtime archive showed no MiniZip library or executable under the inspected binary and library paths. WinterGrid uses Python zlib for plan compression. The finding remains visible in the scan. [Debian applicability note](https://security-tracker.debian.org/tracker/CVE-2023-45853)
- **CVE-2025-7458**, critical in Trivy, remains open for Bookworm SQLite. The archive contains the shared library and Python extension. This advisory requires arbitrary SQL. WinterGrid persists application data in DynamoDB, and there is no SQL or SQLite upload interface in the application. This reduces current reachability. A runtime feature that accepts SQLite inputs would change that assessment. [Debian SQLite advisory](https://security-tracker.debian.org/tracker/CVE-2025-7458)
- Of the 75 high findings with no fixed version listed in the baseline, 60 are Kerberos findings across four library packages. Server-side KDC and administrative daemon paths are not part of this runtime. No KDC, Kerberos admin daemon, or systemd-homed executable appeared in the inspected baseline layers. Other entries include local account, terminal, package-management, archive and SQLite paths that the Lambda does not expose. Shared native libraries and TLS still run in the container and remain in scope for subsequent scans. These observations describe known call paths and do not close the remaining Debian findings.

### Verification

On the rebuilt image from the earlier P14 remediation run, manual native CP-SAT returned `OPTIMAL`, RoutingModel smoke and runtime pip check passed, and pytest, Ruff and Pygments were absent. Its Linux integration target passed **20/20 in 6.62 seconds** against DynamoDB Local. The preceding image's 20/20 run took 15.32 seconds. The security changes passed offline toolchain wheel and hash verification on Windows. The refreshed credential scan found zero matches across 170 working files and 73 reachable history blobs. That host regression passed **269 backend tests in 109.51 seconds with zero skips**, Ruff, pip check, **30 Vitest tests**, and production build. [Earlier paired scan commands](AWS.md#final-container-security-rebuild-and-scan)

## P14 final predeployment evidence

The retained evidence is in `test-results/predeploy-lambda-9475a6aa5abf42eab327ab75787a4ee4/`. Both reports used Trivy 0.77.0 and identify Linux amd64 Lambda runtimes on Debian 12.15.

| Artifact | Recorded local image ID |
| --- | --- |
| Inspected runtime `wintergrid-lambda:predeploy`, 683,075,750 bytes uncompressed | `sha256:6b5c8bb4f16204a9ef1ba634d1661d6d8e45b6b36a7d1206f63cd05b88c2b702` |
| SAM candidate `api:python311-amd64` | `sha256:78aeb4bd1337bf47467e4bf1d4875d7b3ca361dd8883cc9acc7f2843a6c75d13` |

The runtime's inspection matches its raw scan's image ID, repository digest, architecture and ordered layer IDs. The SAM scan records its own digest, and both `build.toml` and `sam/template.yaml` identify one build for Api, Worker and Recovery. The template points all three functions to the scanned SAM tag. The runtime and SAM candidate have distinct image IDs and layer inventories. The supplied manual run reported a successful SAM BuildKit build, native solver smoke and SAM candidate pip check. The Linux integration log independently records **20 passed in 8.91 seconds** on the integration target. Exit 0 was supplied with the run.

Recomputing `security-summary.json` and `sam-security-comparison.json` from both raw JSON reports reproduced the saved outputs exactly. All **382** package-advisory rows match across the two images after excluding the per-image Trivy fingerprints and layer provenance. Installed and fixed versions, severity, status, package path and PURL all match. No rows were added or removed. Each scan reports **2 critical, 76 high, 166 medium, 119 low and 19 unknown**, with **3 rows listing fixed versions**. The manual Python and npm audits reported zero known vulnerabilities. Their raw audit reports were not in the retained release directory.

The two critical findings are the Debian MiniZip advisory CVE-2023-45853 and SQLite CVE-2025-7458. Bookworm zlib does not build the affected MiniZip component. SQLite remains present and vulnerable if arbitrary SQL can reach it. This synthetic workload uses DynamoDB and exposes no SQL input. All three rows with listed fixes come from pip's embedded setuptools 70.3.0 SBOM component. The installed full setuptools is patched, and pip's vendored `pkg_resources` subset excludes the code paths affected by those advisories, as detailed above. The 379 Debian rows remain subject to future security updates. All findings remain in the raw scans. Restrict any approved pilot to synthetic data, invited users and the approved time window, and review any registry scan changes before executing the deployment change set. [Debian MiniZip assessment](https://security-tracker.debian.org/tracker/CVE-2023-45853) · [Debian SQLite status](https://security-tracker.debian.org/tracker/CVE-2025-7458)

P14 evidence covers local verification and the supplied manual runs. Remaining browser checks include the broader desktop and mobile screenshots and keyboard checklist and visual confirmation of the final status and clock labels. Hosted JWT verification, authorization, alarms and recovery await separate approval. [Browser verification scope](FRONTEND.md#manual-browser-workflow-evidence) · [P15 runbook](P15_DEPLOYMENT.md)
