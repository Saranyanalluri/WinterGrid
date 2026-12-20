# WinterGrid hackathon submission

## Submission description

When a volunteer withdraws, coordinators need to reroute relief supplies without losing track of stock already in someone's custody. WinterGrid uses OR-Tools to allocate scarce blankets and winter kits by urgency and route volunteers against capacity and deadlines. It replans affected work and records reservations, collection, delivery, and shelter receipt in a shared ledger. In the synthetic seed-42 walkthrough, a disruption advanced the plan from version 2 to 3 while protecting the collected load. The shelter confirmed 10 blankets and the ledger reconciled all 194 units. The FastAPI and React application has an AWS SAM design for API Gateway, Lambda, EventBridge, and DynamoDB. The Lambda image ran in AWS SAM Local, and the end-to-end browser-facing workflow ran on loopback. Hosted AWS deployment remains unverified because the account has only 10 unreserved Lambda slots.

- [Source repository](https://github.com/Saranyanalluri/WinterGrid), reviewed revision `b719952`.
- [WinterGrid demo on YouTube](https://www.youtube.com/watch?v=ChKFABBJrXg).
- [Captioned demo video](media/wintergrid-demo.mp4), 88 seconds.
- [Pitch and walkthrough script](DEMO_SCRIPT.md).
- Demo format is local. AWS SAM runs the release Lambda image on Docker, and the browser walkthrough runs on loopback. Neither needs a deployed AWS environment.

The video shows the relief scenario at **0:08**, urgency-first selection and OR-Tools output at **0:25–0:42**, disruption and reassignment at **0:50–1:05**, and the audit trail around **1:11**. The separate SAM command and response below demonstrate AWS usage. The clip itself shows the local application UI.

OpenAI Codex assisted with release verification, documentation, and repository preparation.

## Judge walkthrough

From the repository root in PowerShell, install the pinned dependencies once and start the demo:

```powershell
py -3.11 scripts/dev.py setup --optimization
py -3.11 scripts/dev.py demo
```

On a machine with the dependencies already installed, run only the demo command. Open `http://127.0.0.1:5173`, sign in as **Coordinator**, and follow the [demo steps](../README.md#try-the-demo). Show the initial plan, volunteer withdrawal, revised route, and the inventory and audit views. The launcher uses seed 42 and resets when stopped.

## AWS SAM demonstration

Use Docker Desktop in Linux-container mode, AWS SAM CLI, and the project's [Linux wheelhouse](AWS.md#complete-and-verify-the-synchronized-linux-wheelhouse). The verified build is already available on the submission machine. On a fresh checkout, build it first with `.\.venv\Scripts\python.exe scripts/aws.py sam-build --build-dir test-results/sam-demo` and set `$template` to `test-results/sam-demo/template.yaml` below.

```powershell
$template = 'test-results/predeploy-lambda-ee008eecac374fe28ea77bd3318d0e68/sam/template.yaml'
$env:SAM_CLI_TELEMETRY = '0'
$env:AWS_ACCESS_KEY_ID = 'wintergridlocal'
$env:AWS_SECRET_ACCESS_KEY = 'wintergridlocal'
$env:AWS_SESSION_TOKEN = ''
$env:AWS_EC2_METADATA_DISABLED = 'true'
Remove-Item Env:AWS_PROFILE, Env:AWS_DEFAULT_PROFILE -ErrorAction SilentlyContinue
'{"version":"2.0","rawPath":"/api/v1/health","rawQueryString":"","headers":{},"requestContext":{"domainName":"localhost","http":{"method":"GET","sourceIp":"127.0.0.1"}}}' |
    Set-Content -Encoding ascii test-results/sam-local-health-event.json
sam local invoke Api --template $template --event test-results/sam-local-health-event.json --region us-east-1 --skip-pull-image
```

Use a dedicated PowerShell session for the local AWS variables. The verified response was HTTP 200 with `{"service":"wintergrid","status":"ok"}`. The release also passed 276 backend, 40 frontend, and 20 Linux integration tests. The latter exercised DynamoDB Local, durable worker recovery, and inventory conservation.

The final demo acceptance run used the launcher and sent role-scoped HTTP requests through Vite's `/api` proxy. It confirmed plan versions **1 → 2 → 3**, the assigned volunteer's reservation and collection, recovery with cargo in transit, delivery, shelter receipt, and cross-role access denial. The final balance was **184 available + 0 reserved + 0 in transit + 10 delivered = 194 received**.

## Submission checklist

- [ ] Enter the repository and captioned video links in the submission form.
- [ ] Select the local demo option and include the launch command.
- [ ] Identify AWS SAM, Lambda, DynamoDB, EventBridge, API Gateway, Cognito, and Amplify as the deployment design. Mark hosted deployment as pending.
- [ ] State that operational data is synthetic and that hosted Cognito, EventBridge delivery, and browser checks are pending. The [release evidence](SECURITY.md#reviewed-release-candidate) records the image findings.

Winter Hacks requires a public repository, a short writeup, and a public or unlisted YouTube demo under three minutes that shows AWS usage. The linked upload is 2:57 and its public player metadata reports it playable. Check the YouTube footage for the AWS demonstration and confirm participant eligibility, enrollment verification, and submission through the event form. [Official Winter Hacks rules](https://www.wemakedevs.org/aws/winter/rules)

The Free account showed 10 unreserved Lambda slots. The current worker and recovery events can contend with API requests for those slots. Per-operation leases protect the ledger, while API throttling does not limit background executions. The approved cloud pilot was not provisioned.
