# Pre-deployment checklist

Complete every box in order before running the [P15 runbook](P15_DEPLOYMENT.md). Run commands from the repository root in ordinary PowerShell. Do not skip a failed step: stop and fix it first.

## 1. Merge the code

- [ ] Pull request #1 (`review/improvements`) is reviewed and merged into `main`. All four CI checks passed on December 19.
- [ ] Your local copy is on the merged `main`:

```powershell
git checkout main
git pull
git log -1 --oneline
```

## 2. Install the tools on the deploying computer

| Tool | Why | Check |
| --- | --- | --- |
| Python 3.11 and project setup | Tests and scripts | `py -3.11 scripts/dev.py setup --optimization --inventory` |
| Node.js 22.12+, 24 or 26 | Frontend build | `node --version` |
| Docker Desktop (Linux containers) | DynamoDB Local, Lambda image | `docker version` |
| AWS CLI v2 | Every AWS step | `aws --version` |
| AWS SAM CLI | Build the Lambda image | `sam --version` |
| Trivy | Security scan of the image | `trivy --version` |

- [ ] All six tools are installed and their checks succeed.
- [ ] `PYTHONPATH` is not set to another Python version. On a computer where it is, clear it for the session:

```powershell
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
```

- [ ] The Linux wheelhouse `.wheelhouse/linux-amd64` is populated. See [the wheelhouse instructions](AWS.md#complete-and-verify-the-synchronized-linux-wheelhouse).

## 3. Run the full test suite against DynamoDB Local

This run was skipped on December 19 because Docker was unavailable. It must report **zero skips**.

```powershell
docker compose up -d dynamodb
.\.venv\Scripts\python.exe scripts/dev.py inventory probe
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_ENDPOINT = 'http://127.0.0.1:8000'
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
New-Item -ItemType Directory -Force test-results | Out-Null
.\.venv\Scripts\python.exe -m pytest -q --basetemp ("test-results/pytest-" + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m ruff check .
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

- [ ] Pytest reports **276 passed and 0 skipped**, or more if tests were added.
- [ ] Ruff, Vitest and the production build pass.

## 4. Rebuild, test and scan the backend image

The backend changed after the last approved image, so the image pinned in the runbook (`sha256:78aeb4bd…`) no longer matches the code. **Do not deploy the old image.**

- [ ] Run every command in [Final local Lambda release checks](AWS.md#final-local-lambda-release-checks). Each step must finish without an error.
- [ ] The integration log shows **zero skips**.
- [ ] Record the new values for the runbook:

```powershell
docker image inspect api:python311-amd64 --format '{{.Id}}'   # new $approvedId
$release                                                      # new $evidence folder
```

- [ ] In [P15_DEPLOYMENT.md](P15_DEPLOYMENT.md), section "ECR and backend change set", replace:
  - `$evidence` with the new `test-results/predeploy-lambda-…` folder,
  - `$approvedId` with the new image ID,
  - `$tag` with a new tag, for example `p15-sam-<first 12 characters of the new ID>`.

## 5. Approve the scan results

- [ ] Open `$release/sam-security-comparison.json`. Compare it with the previous result: 382 findings, including 2 critical and 76 high.
- [ ] A named team member approves the remaining findings for a time-limited synthetic pilot. If the count of critical or high findings rose, investigate before you approve.

## 6. Get the AWS approvals and decide the settings

| Decision | Value |
| --- | --- |
| AWS account ID (12 digits) | |
| Region (runbook default `us-east-1`) | |
| Operator email for budget and alarm emails | |
| Budget alert (runbook default USD 5/month) | |
| Pilot end date and teardown owner | |
| Tester emails and roles (coordinator, shelter, volunteer) | |
| Amplify site password (share privately) | |

- [ ] Every row is filled in and approved by the person responsible for the AWS account.
- [ ] Your IAM Identity Center permission set can create CloudFormation, IAM roles, Lambda, API Gateway, DynamoDB, EventBridge, SQS, SNS, CloudWatch, ECR, Cognito, Amplify and Budgets resources.

## 7. Plan the security headers for the zip upload

The runbook uploads the frontend as a zip. Amplify ignores `customHttp.yml` for zip uploads, so add the headers with one command. Run it after the runbook's "Amplify Hosting upload" step, in the same PowerShell window:

```powershell
Invoke-PilotAws amplify update-app --app-id $hostApp.id --custom-headers (Get-Content customHttp.yml -Raw) --query app.appId
```

- [ ] This command is added to your deployment notes.

## 8. Deploy and verify

- [ ] Follow [P15_DEPLOYMENT.md](P15_DEPLOYMENT.md) from top to bottom, with the updated image values from step 4.
- [ ] Every smoke test in "Hosted smoke tests" passes. The final inventory must show 184 available, 0 reserved, 0 in transit, 10 delivered and 194 received.
- [ ] Open the hosted site, press F12 and check the Console. There must be no Content-Security-Policy errors, and map tiles and API data must load.
- [ ] The test SNS email reached the operator.
- [ ] Update [STATE](STATE.md) and [DEVELOPMENT_LOG](../DEVELOPMENT_LOG.md) with the results, stack name and image digest.

## If something fails

- Before the change set runs, nothing has been created in your stack. Fix the issue and repeat the step.
- After deployment, use the [rollback procedure](AWS.md#deployment-readiness-and-rollback) or the runbook's "Teardown and rollback" section.
- Never enable `WINTERGRID_DEMO_AUTH` or `WINTERGRID_STORAGE=memory` in AWS. The API refuses to start with either in cloud mode.
