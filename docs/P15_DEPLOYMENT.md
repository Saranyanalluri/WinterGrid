# P15 restricted synthetic pilot runbook

Run these PowerShell blocks in order from the repository root **only after explicit approval of the account, region, spend, residual scan findings and pilot end date**. The runbook uses temporary AWS credentials, a dedicated pilot stack, administrator-created Cognito accounts and a password-protected Amplify branch. Use the seed-42 synthetic fixture and invited testers. The approval for this runbook covers preparation only. [P14 security evidence](SECURITY.md#p14-final-predeployment-evidence) · [Pilot estimate](AWS.md#p15-deployment-checklist-and-pilot-estimate)

## Identity, spend and notifications

Use an organization-issued IAM Identity Center permission set in the approved account. It needs the named pilot resource actions below, CloudFormation and the permissions to create the template's scoped roles, and DynamoDB access for seeding the pilot table. Keep operator AWS access separate from Cognito application users.

```powershell
$ErrorActionPreference = 'Stop'
$env:AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = 'true'
$profile = 'wintergrid-pilot'
$region = 'us-east-1' # Set to the approved region.
$account = Read-Host 'Approved 12-digit AWS account ID'
if ($account -notmatch '^\d{12}$') { throw 'Invalid AWS account ID' }
$email = Read-Host 'Approved operator email for spend and alarm notifications'
$suffix = [guid]::NewGuid().ToString('N').Substring(0, 8)
$stack = "wintergrid-pilot-$suffix"
$work = "test-results/$stack"
New-Item -ItemType Directory -Path $work | Out-Null
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
aws configure sso --profile $profile
if ($LASTEXITCODE) { throw 'SSO configuration failed' }
aws sso login --profile $profile
if ($LASTEXITCODE) { throw 'SSO login failed' }

function Invoke-PilotAws {
    & aws --profile $profile --region $region --no-cli-pager @args
    if ($LASTEXITCODE) { throw "AWS CLI command failed with exit $LASTEXITCODE" }
}
function Assert-PilotAccount {
    $identity = Invoke-PilotAws sts get-caller-identity --output json | ConvertFrom-Json
    if ($identity.Account -ne $account) { throw 'AWS profile is in a different account' }
    $identity.Arn
}
function Write-PilotJson([string]$Path, $Value) {
    [IO.File]::WriteAllText((Join-Path (Get-Location).Path $Path),
        ($Value | ConvertTo-Json -Depth 100), [Text.UTF8Encoding]::new($false))
}
Assert-PilotAccount
$budget = @{
    AccountId = $account
    Budget = @{ BudgetName=$stack; BudgetType='COST'; TimeUnit='MONTHLY'; BudgetLimit=@{Amount='5'; Unit='USD'} }
    NotificationsWithSubscribers = @(50,80,100 | ForEach-Object {
        @{
            Notification = @{ NotificationType='ACTUAL'; ComparisonOperator='GREATER_THAN'; Threshold=$_; ThresholdType='PERCENTAGE' }
            Subscribers = @(@{ SubscriptionType='EMAIL'; Address=$email })
        }
    })
}
Write-PilotJson "$work/budget.json" $budget
Invoke-PilotAws budgets create-budget --cli-input-json "file://$work/budget.json"
$topic = Invoke-PilotAws sns create-topic --name "$stack-alarms" --query TopicArn --output text
Invoke-PilotAws sns subscribe --topic-arn $topic --protocol email --notification-endpoint $email
```

Confirm the SNS subscription before smoke testing. The suggested USD 5 AWS Budget is an account-wide alert threshold and requires approval. Budget data can lag usage. Set a fixed teardown time and check Cost Explorer during and after the pilot. Access is limited to invited users, worker concurrency is one, and logs are retained for seven days. [Temporary AWS CLI credentials](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) · [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)

## Reserve the frontend origin and configure Cognito

Create a dedicated static app and set its site password before uploading any content. Distribute the password and Cognito invitations through an approved private channel.

```powershell
$hostApp = Invoke-PilotAws amplify create-app --name $stack --platform WEB --query 'app.{id:appId,domain:defaultDomain}' --output json | ConvertFrom-Json
$branch = 'pilot'
Invoke-PilotAws amplify create-branch --app-id $hostApp.id --branch-name $branch --stage DEVELOPMENT --no-enable-auto-build --query branch.branchName --output text
$origin = "https://$branch.$($hostApp.domain)"
$password = Read-Host 'Unique Amplify pilot site password' -AsSecureString
$passwordValue = [Net.NetworkCredential]::new('', $password).Password
$basicAuth = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("pilot:$passwordValue"))
try {
    $protected = Invoke-PilotAws amplify update-branch --app-id $hostApp.id --branch-name $branch --enable-basic-auth --basic-auth-credentials $basicAuth --query branch.enableBasicAuth --output text
    if ($protected -ne 'True') { throw 'Amplify branch password protection is inactive' }
} finally {
    Remove-Variable basicAuth,passwordValue,password
}

$pool = Invoke-PilotAws cognito-idp create-user-pool --pool-name $stack --user-pool-tier LITE --admin-create-user-config AllowAdminCreateUserOnly=true --query UserPool.Id --output text
$issuer = "https://cognito-idp.$region.amazonaws.com/$pool"
$domain = "$stack-$account"
Invoke-PilotAws cognito-idp create-user-pool-domain --domain $domain --user-pool-id $pool --managed-login-version 1
$loginBase = "https://$domain.auth.$region.amazoncognito.com"
$callback = 'http://localhost:8765/callback'
$scope = 'wintergrid/access'
Invoke-PilotAws cognito-idp create-resource-server --user-pool-id $pool --identifier wintergrid --name WinterGrid --scopes 'ScopeName=access,ScopeDescription=Access the WinterGrid pilot'
$client = Invoke-PilotAws cognito-idp create-user-pool-client --user-pool-id $pool --client-name "$stack-browser" --no-generate-secret --allowed-o-auth-flows-user-pool-client --allowed-o-auth-flows code --allowed-o-auth-scopes openid $scope --callback-urls $callback --logout-urls $callback --supported-identity-providers COGNITO --access-token-validity 15 --token-validity-units 'AccessToken=minutes' --prevent-user-existence-errors ENABLED --query UserPoolClient.ClientId --output text

function New-PilotUser([string]$Username, [string]$Group) {
    if ($Group -notmatch '^wintergrid-(coordinator|shelter-shelter-\d{3}|volunteer-volunteer-\d{3})$') {
        throw 'Use exactly one supported WinterGrid group per tester'
    }
    $invite = Read-Host "Approved invitation email for $Username"
    Invoke-PilotAws cognito-idp create-group --user-pool-id $pool --group-name $Group --query Group.GroupName --output text
    Invoke-PilotAws cognito-idp admin-create-user --user-pool-id $pool --username $Username --user-attributes "Name=email,Value=$invite" --desired-delivery-mediums EMAIL --query User.UserStatus --output text
    Invoke-PilotAws cognito-idp admin-add-user-to-group --user-pool-id $pool --username $Username --group-name $Group
}
New-PilotUser 'coordinator' 'wintergrid-coordinator'
New-PilotUser 'shelter-one' 'wintergrid-shelter-shelter-001'
```

Use the client ID as `JwtAudience`. The OAuth requests below intentionally omit the optional resource binding so the access token uses `client_id` for audience checking. The gateway and backend both require `wintergrid/access`. Entity groups use the full fixture ID after the role prefix. For example, `wintergrid-shelter-shelter-001` binds to `shelter-001`. Wait for the managed sign-in domain to become available. [Cognito authorization endpoint](https://docs.aws.amazon.com/cognito/latest/developerguide/authorization-endpoint.html) · [Custom OAuth scopes](https://docs.aws.amazon.com/cognito/latest/developerguide/cognito-user-pools-define-resource-servers.html)

## ECR and backend change set

Upload exactly the previously scanned and native-smoke-tested SAM candidate. Do all identity checks before creating the repository. The local image ID and remote ECR manifest digest identify different objects. Docker's platform-specific push publishes the Linux amd64 manifest without the build attestation index. Retain the local scan, metadata and candidate ID for provenance. [Docker push](https://docs.docker.com/reference/cli/docker/image/push/) · [Lambda image requirements](https://docs.aws.amazon.com/lambda/latest/dg/images-create.html)

```powershell
Assert-PilotAccount
# Use the newest release-check folder from "Final local Lambda release checks" (AWS.md).
$evidence = (Get-ChildItem test-results -Directory -Filter 'predeploy-lambda-*' |
    Where-Object { Test-Path (Join-Path $_.FullName 'vulnerabilities-sam.json') } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName
if (-not $evidence) { throw 'Run the final local Lambda release checks first' }
$samScan = Get-Content "$evidence/vulnerabilities-sam.json" -Raw | ConvertFrom-Json
$candidate = 'api:python311-amd64'
$approvedId = $samScan.Metadata.ImageID
if ($approvedId -notmatch '^sha256:[0-9a-f]{64}$') { throw 'The scan does not record an image ID' }
Write-Host "Scanned SAM candidate: $approvedId (evidence $evidence)"
if ((Read-Host 'Type the first 12 characters after sha256: to approve this scanned image') -cne $approvedId.Substring(7, 12)) {
    throw 'Image approval not confirmed'
}
$actual = docker image inspect $candidate --format '{{.Id}} {{.Os}}/{{.Architecture}}'
if ($LASTEXITCODE -or $samScan.Metadata.ImageID -ne $approvedId -or $actual -ne "$approvedId linux/amd64") {
    throw 'Local candidate differs from the approved scanned image'
}
$repo = Invoke-PilotAws ecr create-repository --repository-name $stack --image-tag-mutability IMMUTABLE --image-scanning-configuration scanOnPush=true --query 'repository.repositoryUri' --output text
$registry = $repo.Split('/')[0]
$auth = Invoke-PilotAws ecr get-login-password
try {
    $auth | docker login --username AWS --password-stdin $registry
    if ($LASTEXITCODE) { throw 'ECR login failed' }
} finally {
    Remove-Variable auth
}
$tag = 'p15-sam-' + $approvedId.Substring(7, 12)
docker image tag $candidate "${repo}:$tag"
if ($LASTEXITCODE) { throw 'Candidate tag failed' }
docker image push --platform linux/amd64 "${repo}:$tag"
if ($LASTEXITCODE) { throw 'ECR image upload failed' }
$remoteImage = Invoke-PilotAws ecr describe-images --repository-name $stack --image-ids "imageTag=$tag" --query 'imageDetails[0]' --output json | ConvertFrom-Json
if ($remoteImage.imageManifestMediaType -notin @('application/vnd.docker.distribution.manifest.v2+json', 'application/vnd.oci.image.manifest.v1+json')) {
    throw 'Expected a single image manifest in ECR'
}
$imageUri = "$repo@$($remoteImage.imageDigest)"
Write-PilotJson "$work/pilot-resources.json" @{
    account=$account; region=$region; profile=$profile; stack=$stack; appId=$hostApp.id
    userPoolId=$pool; cognitoDomain=$domain; topicArn=$topic; registry=$registry
}
$policy = @{Version='2012-10-17'; Statement=@(@{
    Sid='LambdaECRImageRetrievalPolicy'; Effect='Allow'; Principal=@{Service='lambda.amazonaws.com'}
    Action=@('ecr:BatchGetImage','ecr:GetDownloadUrlForLayer')
})}
Write-PilotJson "$work/ecr-policy.json" $policy
Invoke-PilotAws ecr set-repository-policy --repository-name $stack --policy-text "file://$work/ecr-policy.json" --query repositoryName --output text

$template = Get-Content infra/template.json -Raw | ConvertFrom-Json
foreach ($function in @('Api','Worker','Recovery')) {
    $template.Resources.$function.Properties | Add-Member -NotePropertyName ImageUri -NotePropertyValue $imageUri -Force
}
$deploymentTemplate = "$work/template.json"
Write-PilotJson $deploymentTemplate $template
Write-PilotJson "$work/image.json" @{ localImageId=$approvedId; registryImage=$imageUri; mediaType=$remoteImage.imageManifestMediaType }
$change = 'initial-synthetic-pilot'
$parameters = @(
    "ParameterKey=JwtIssuer,ParameterValue=$issuer", "ParameterKey=JwtAudience,ParameterValue=$client",
    "ParameterKey=JwtScope,ParameterValue=$scope", "ParameterKey=CorsOrigins,ParameterValue=$origin",
    "ParameterKey=AlarmTopicArn,ParameterValue=$topic", 'ParameterKey=LogRetentionDays,ParameterValue=7',
    'ParameterKey=WorkerConcurrency,ParameterValue=1'
)
Invoke-PilotAws cloudformation create-change-set --stack-name $stack --change-set-name $change --change-set-type CREATE --template-body "file://$deploymentTemplate" --capabilities CAPABILITY_IAM --parameters @parameters
Invoke-PilotAws cloudformation wait change-set-create-complete --stack-name $stack --change-set-name $change
Invoke-PilotAws cloudformation describe-change-set --stack-name $stack --change-set-name $change --query '{Status:Status,Changes:Changes[].ResourceChange}'
```

For ECR basic scanning, wait for the scan and save the results. If the approved account uses enhanced scanning, inspect the corresponding Inspector findings from that account before executing the change set.

```powershell
Invoke-PilotAws ecr wait image-scan-complete --repository-name $stack --image-id "imageDigest=$($remoteImage.imageDigest)"
$ecrFindings = Invoke-PilotAws ecr describe-image-scan-findings --repository-name $stack --image-id "imageDigest=$($remoteImage.imageDigest)" --output json | ConvertFrom-Json
Write-PilotJson "$work/ecr-findings.json" $ecrFindings
```

Review any additional findings before executing the change set. Confirm all three functions reference the recorded digest, Cognito and CORS values target the approved pilot, and the stack contains only reviewed resources. Execute the reviewed change set only while the separate deployment authorization is in force.

```powershell
if ((Read-Host "Type DEPLOY $stack after reviewing the change set") -cne "DEPLOY $stack") {
    throw 'Change set remains unexecuted'
}
Assert-PilotAccount
Invoke-PilotAws cloudformation execute-change-set --stack-name $stack --change-set-name $change
Invoke-PilotAws cloudformation wait stack-create-complete --stack-name $stack
$outputs = Invoke-PilotAws cloudformation describe-stacks --stack-name $stack --query 'Stacks[0].Outputs' --output json | ConvertFrom-Json
$apiBase = ($outputs | Where-Object OutputKey -eq ApiBaseUrl).OutputValue
$table = ($outputs | Where-Object OutputKey -eq OperationsTableName).OutputValue
Write-PilotJson "$work/stack-outputs.json" $outputs
& $python scripts/aws.py seed-demo --execute --profile $profile --region $region --expected-account $account --stack $stack --seed 42
if ($LASTEXITCODE) { throw 'Synthetic seed failed' }
```

## Amplify Hosting upload

Build with the public API origin, upload the contents of `dist`, then apply the headers from `customHttp.yml`. After sign-in, open the browser console on the hosted site and confirm there are no Content-Security-Policy errors for map tiles or API calls. The Amplify branch password protects the frontend and Cognito protects API operations. [Amplify manual deployments](https://docs.aws.amazon.com/amplify/hosting/userguide/manual-deploys.html)

```powershell
$env:VITE_API_BASE_URL = $apiBase
npm.cmd --prefix frontend run build
if ($LASTEXITCODE) { throw 'Frontend build failed' }
Remove-Item Env:VITE_API_BASE_URL
$zip = "$work/frontend.zip"
Compress-Archive -Path 'frontend/dist/*' -DestinationPath $zip
$job = Invoke-PilotAws amplify create-deployment --app-id $hostApp.id --branch-name $branch --output json | ConvertFrom-Json
Invoke-WebRequest -UseBasicParsing -Method Put -Uri $job.zipUploadUrl -InFile $zip | Out-Null
Invoke-PilotAws amplify start-deployment --app-id $hostApp.id --branch-name $branch --job-id $job.jobId --query jobSummary.status --output text
$hostingStatus = ''
for ($i = 0; $i -lt 40; $i++) {
    $hostingStatus = Invoke-PilotAws amplify get-job --app-id $hostApp.id --branch-name $branch --job-id $job.jobId --query job.summary.status --output text
    if ($hostingStatus -in @('SUCCEED','FAILED','CANCELLED')) { break }
    Start-Sleep -Seconds 5
}
if ($hostingStatus -ne 'SUCCEED') { throw "Amplify reported $hostingStatus" }
# Manual (zip) deployments ignore customHttp.yml, so apply the hosting security headers explicitly.
Invoke-PilotAws amplify update-app --app-id $hostApp.id --custom-headers file://customHttp.yml --query app.appId --output text
```

## Hosted smoke tests

Use managed sign-in via OAuth authorization code and PKCE. The loopback callback is an operator-only token exercise. No callback service is needed. After the browser redirects to the loopback address, copy the full address bar value even if the page shows a connection error. Use a fresh private browser session for each identity to avoid reusing the previous managed-login session. Paste only the resulting access token in the WinterGrid sign-in dialog. [Cognito PKCE](https://docs.aws.amazon.com/cognito/latest/developerguide/using-pkce-in-authorization-code.html)

```powershell
function ConvertTo-Base64Url([byte[]]$Bytes) {
    [Convert]::ToBase64String($Bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}
function Get-PilotAccessToken {
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $rng.GetBytes($bytes)
        $verifier = ConvertTo-Base64Url $bytes
        $pkce = ConvertTo-Base64Url ($sha.ComputeHash([Text.Encoding]::ASCII.GetBytes($verifier)))
        $rng.GetBytes($bytes)
        $state = ConvertTo-Base64Url $bytes
    } finally {
        $sha.Dispose()
        $rng.Dispose()
    }
    $redirect = [uri]::EscapeDataString($callback)
    $wanted = [uri]::EscapeDataString("openid $scope")
    Write-Host "$loginBase/oauth2/authorize?response_type=code&client_id=$client&redirect_uri=$redirect&scope=$wanted&state=$state&code_challenge_method=S256&code_challenge=$pkce"
    $privateRedirect = Read-Host 'Paste the loopback address after sign-in' -AsSecureString
    $url = [uri]([Net.NetworkCredential]::new('', $privateRedirect).Password)
    if ($url.GetLeftPart([System.UriPartial]::Path) -cne $callback) { throw 'Unexpected callback URL' }
    Add-Type -AssemblyName System.Web
    $query = [System.Web.HttpUtility]::ParseQueryString($url.Query)
    if ($query['state'] -cne $state -or -not $query['code']) { throw 'OAuth callback failed validation' }
    $tokens = Invoke-RestMethod "$loginBase/oauth2/token" -Method Post -ContentType 'application/x-www-form-urlencoded' -Body @{
        grant_type='authorization_code'; client_id=$client; redirect_uri=$callback
        code=$query['code']; code_verifier=$verifier
    }
    if (-not $tokens.access_token) { throw 'Cognito did not return an access token' }
    $tokens.access_token
}
function Assert-PilotHttpStatus([string]$Uri, [int]$Status, [hashtable]$Headers = @{}) {
    try {
        $actual = (Invoke-WebRequest $Uri -UseBasicParsing -Headers $Headers).StatusCode
    } catch {
        if (-not $_.Exception.Response) { throw }
        $actual = [int]$_.Exception.Response.StatusCode
    }
    if ($actual -ne $Status) { throw "Expected HTTP $Status, received $actual" }
}
$base = "$apiBase/api/v1"
if ((Invoke-RestMethod "$base/health").status -ne 'ok' -or -not (Invoke-RestMethod "$base/ready").initialized) {
    throw 'Backend is unhealthy or the synthetic fixture is missing'
}
Assert-PilotHttpStatus "$base/dashboard" 401
Assert-PilotHttpStatus "$origin/" 401
$cors = Invoke-WebRequest "$base/dashboard" -UseBasicParsing -Method Options -Headers @{
    Origin=$origin; 'Access-Control-Request-Method'='GET'; 'Access-Control-Request-Headers'='authorization'
}
if ($cors.Headers['Access-Control-Allow-Origin'] -ne $origin) { throw 'CORS origin mismatch' }

$coordinator = Get-PilotAccessToken
$ops = @{ Authorization="Bearer $coordinator"; Origin=$origin }
$map = Invoke-RestMethod "$base/operations-map" -Headers $ops
if (-not $map.synthetic -or $map.plan.version -ne 1) { throw 'Use a fresh synthetic fixture' }
$op = [guid]::NewGuid().ToString()
$body = @{operation_id=$op; expected_plan_version=1; demand_ids=@('demand-0001')} | ConvertTo-Json
Invoke-RestMethod "$base/plans" -Headers $ops -Method Post -ContentType 'application/json' -Body $body
for ($i = 0; $i -lt 90; $i++) {
    $result = Invoke-RestMethod "$base/operations/$op" -Headers $ops
    if ($result.status -notin @('pending','running','deferred')) { break }
    Start-Sleep -Seconds 3
}
if ($result.status -ne 'succeeded' -or $result.result.new_version -ne 2) { throw "Planning reported $($result.status)" }
$map = Invoke-RestMethod "$base/operations-map" -Headers $ops
$assignment = $map.routes | Where-Object { $_.commitments.allocation.demand_id -contains 'demand-0001' } | Select-Object -First 1
if (-not $assignment) { throw 'Expected a Blanket assignment' }
New-PilotUser 'assigned-volunteer' "wintergrid-volunteer-$($assignment.route.volunteer_id)"
$shelterToken = Get-PilotAccessToken
$shelterHeaders = @{ Authorization="Bearer $shelterToken"; Origin=$origin }
Assert-PilotHttpStatus "$base/portal/shelter" 200 $shelterHeaders
Assert-PilotHttpStatus "$base/shelters/shelter-002" 404 $shelterHeaders
Assert-PilotHttpStatus "$base/inventory" 403 $shelterHeaders
```

Sign in on the hosted site as the assigned volunteer using a fresh `Get-PilotAccessToken` result. Verify the scoped portal and rejection when requesting another volunteer's entity at `/api/v1/volunteers/{entity_id}`. With the assigned booking, collect the blankets, report a disruption, wait for the queued operation, and verify the protected booking and coordinator recovery alert. Complete the synthetic handoff, return to available, then confirm the shelter receipt. Hosted jobs run through EventBridge and Lambda. Check the final synthetic inventory and the notification path before opening access to the invited group.

```powershell
$metrics = Invoke-RestMethod "$base/metrics" -Headers $ops
if (-not $metrics.inventory_conserved -or $metrics.received_quantity -ne 194 -or
    $metrics.stock.available -ne 184 -or $metrics.stock.reserved -ne 0 -or
    $metrics.stock.in_transit -ne 0 -or $metrics.stock.delivered -ne 10) {
    throw 'Synthetic inventory did not reconcile after delivery'
}
$failureQueue = ($outputs | Where-Object OutputKey -eq FailureQueueUrl).OutputValue
Invoke-PilotAws sqs get-queue-attributes --queue-url $failureQueue --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible
Invoke-PilotAws cloudwatch describe-alarms --alarm-name-prefix $stack --query 'MetricAlarms[].{Alarm:AlarmName,State:StateValue}'
Invoke-PilotAws sns list-subscriptions-by-topic --topic-arn $topic --query 'Subscriptions[].SubscriptionArn'
Invoke-PilotAws sns publish --topic-arn $topic --subject 'WinterGrid pilot notification smoke' --message 'Synthetic pilot notification test.'
```

Record tested outcomes by role, live CORS responses, operation IDs, plan versions, writer and worker evidence, and conservation. Verify that the SNS smoke reaches the subscribed operator. Keep operating system and browser artifacts separate from receipts. Cloud interruption and recovery, the full visual checklist and any missed smoke steps stay open until individually verified.

## Teardown and rollback

At the approved end time, disable pilot access and drain or reconcile in-flight operations before removal. Use the CLI helper definitions and values from `pilot-resources.json` and `stack-outputs.json` if working in a new shell. For a failed upgrade with a known-good predecessor, use the [rollback procedure](AWS.md#deployment-readiness-and-rollback). Run deletion only with separate approval for the named pilot. Retain the budget alert until billing settles.

```powershell
Assert-PilotAccount
if ((Read-Host "Type TEARDOWN $stack") -cne "TEARDOWN $stack") { throw 'Teardown cancelled' }
Invoke-PilotAws amplify delete-app --app-id $hostApp.id --query app.appId
Invoke-PilotAws cloudformation delete-stack --stack-name $stack
Invoke-PilotAws cloudformation wait stack-delete-complete --stack-name $stack
Invoke-PilotAws cognito-idp delete-user-pool-domain --domain $domain --user-pool-id $pool
Invoke-PilotAws cognito-idp delete-user-pool --user-pool-id $pool
Invoke-PilotAws ecr delete-repository --repository-name $stack --force --query repository.repositoryName
Invoke-PilotAws sns delete-topic --topic-arn $topic
docker logout $registry
if ($LASTEXITCODE) { throw 'Docker registry logout failed' }
```

CloudFormation retains the DynamoDB table. Review its recorded identity and retention needs. Deleting it also ends its continuous backup history. Only after explicit approval to remove the synthetic ledger, use the saved table output from this pilot.

```powershell
Assert-PilotAccount
if ((Read-Host "Type DELETE $table to remove the retained synthetic table") -ceq "DELETE $table") {
    Invoke-PilotAws dynamodb delete-table --table-name $table --query TableDescription.TableName
    Invoke-PilotAws dynamodb wait table-not-exists --table-name $table
}
# Once costs have settled and the operator approves removing the alert:
Invoke-PilotAws budgets delete-budget --account-id $account --budget-name $stack
```
