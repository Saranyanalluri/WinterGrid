# Frontend foundation

WinterGrid is a React and TypeScript command center for Delhi winter relief. The interface shows API-provided data after a session is connected. The local API's initialized fixture and dashboard response identify the synthetic demo. Unavailable figures display a dash, and an API response with zero records displays zero or an empty state as appropriate.

## Design tokens

The CSS variables in [style.css](../frontend/src/style.css) define the palette, spacing, panel radii, sidebar width, and visible keyboard focus ring. System typography keeps the app available without an external font service.

| Purpose | Token or value |
| --- | --- |
| Page background | `--canvas` · `#0a1220` |
| Sidebar and header | `--sidebar` · `#0d1727` |
| Panel surfaces | `--surface` · `#111e30`, `--surface-raised` · `#17263a` |
| Text | `--text` · `#eaf1fb`, `--muted` · `#a2b4cc` |
| Primary control and focus | `--accent` · `#5ee6d0`, `--accent-ink` · `#072720` |
| Recovery and failures | `--red` · `#ff9ba6` |
| Pending, degraded and attention | `--amber` · `#ffd282` |
| Available, active and succeeded | `--green` · `#76e5ae` |
| Layout | 20 px default panel gap, 12 px panel radius, 242 px default sidebar |

Desktop has persistent navigation. At 960 px and below, a labelled menu opens a modal navigation sheet. At 680 px and below, dashboard panels stack and the metric grid uses two columns. Tables scroll in their own labelled region to preserve page width.

## Structure and navigation

- [App.tsx](../frontend/src/App.tsx) owns the shell, API readiness, login and sign-out dialogs, header session status, and route selection.
- [navigation.ts](../frontend/src/navigation.ts) defines the nine workspaces, role hints, and bookmarkable hash paths. An operation link such as `#/plans?operation=plan-42` preserves its ID across reloads. No server-side route rewrite is needed.
- [pages.tsx](../frontend/src/pages.tsx) connects Command Center to dashboard and inventory summaries, Inventory to stock, Shelters and Volunteers to directories, Delivery Plans to routes and plan history, Disruption Center to event history, Audit History to inventory audit, and Analytics to inventory reconciliation. Operations Map shows location and route records. Interactive mapping, richer analytics, and portal workflows follow in P10 and P11.
- [ui.tsx](../frontend/src/ui.tsx) provides buttons, badges, cards, labelled tables, native dialogs, feedback states, and recoverable route error boundaries. Lists use API pagination.
- [hooks.ts](../frontend/src/hooks.ts) handles browser connectivity and abortable resource requests. The operation tracker reads existing jobs only. Pending, running, and deferred jobs poll every three seconds. Network and transient service failures back off up to 30 seconds. Terminal states, unauthorized responses, route exits, and session changes stop the active poll.

## API and authentication

The client consumes TypeScript types generated from the [OpenAPI contract](openapi.json). Run `npm --prefix frontend run api:generate` after updating the contract. The production build checks that the generated types match the source. API paths resolve through the local Vite proxy or the public `VITE_API_BASE_URL` setting. Only configure trusted API origins. The client sends a connected bearer token in the authorization header, prevents automatic redirects for API requests, and displays consistent messages for access, network, validation, and service failures. The API correlation reference is displayed when available.

The session form accepts an issued token, keeps it in memory, and offers a role view for opaque local demo tokens. A JWT role hint can select the interface view. It is unverified in the browser and only controls presentation. The backend enforces roles, credentials and resource ownership. Reload and sign-out clear the token. The operation ID in the URL remains available for reconnecting to the same job after signing in. Set only the public API origin in frontend build variables.

## Accessibility and verification

Landmarks identify navigation and main content. The skip link and route changes move focus to the page heading. Native modal dialogs contain focus, support Escape, and restore the previous focus when dismissed. Fields have visible labels. Statuses use text with semantic colors, aria-live announcements, and consistent focus outlines. Loading, empty, offline, unauthorized and unexpected error states have explicit messages. Sign-out asks for confirmation.

Run the local checks from the repository root.

```powershell
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
$base = Join-Path (Get-Location) ('test-results/p9-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -m pytest -q --basetemp $base
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pip check
```

Windows verification passed 18 Vitest tests covering shell markup, status and focus contracts, contrast, responsive CSS rules, role-filtered navigation, the typed client's request and error behavior, and polling through completion or cancellation. TypeScript and Vite production build passed. The backend passed all 223 tests in 52.64 seconds with zero skips against DynamoDB Local. Ruff and pip check passed.

A loopback HTTP smoke test used Vite and the real FastAPI service with a disposable DynamoDB Local table. The frontend returned HTTP 200. The authorized synthetic dashboard returned 10 shelters, 5 volunteers, 159 available units across resource types, and 2 planned routes. Its plan operation reported `succeeded`; an invalid token returned HTTP 401. The smoke test checked the configured API origin and CORS response.

Desktop and mobile screenshots and browser-level keyboard checks remain pending. Chrome and Edge both exited before loading even a blank page because their GPU child process was denied in the restricted Windows session. On a normal workstation, launch the local API and frontend, connect a synthetic demo session, and verify captures at 1440 px and 390 px. Check Tab order, Escape and focus restoration in navigation and confirmation dialogs, the skip link, and table scrolling at the smaller width. [API setup](API.md)

## P10 dashboard, map, and workflows

The coordinator's `GET /api/v1/operations-map` response supplies the plan version, synthetic provenance, planning clock, warehouse and shelter coordinates, demand urgency, observed deliveries, stock by resource, ordered routes, and booking statuses. The API fences the plan head during projection. Stock and delivery records are live observations and can advance independently of the plan. The dashboard distinguishes outstanding units from delivered quantities. Inventory keeps catalog units separate.

The map connects stops in plan order. Dashed segments and route distances represent estimates from the planning matrix. Actual road geometry and distance are unavailable. A volunteer marker indicates a planned departure location for an assigned route. GPS positions are unavailable. Route details show capacity, peak planned load, and published allocations. Collected and completed allocations are marked protected, and recovery alerts reflect the planner's recorded state.

Leaflet 1.9.4 is an integrity-locked npm dependency. Vite loads its JavaScript, stylesheet and referenced images from the frontend origin. Tile requests still go to OpenStreetMap when the basemap is visible. Hiding the basemap, a tile failure, or going offline leaves the operational overlay, map controls and footer attribution available. Routes render on Canvas, with the labelled site and route inspector providing keyboard access to the same details. The inspector also works when the map library fails. [Leaflet reference](https://leafletjs.com/reference-1.9.4.html) · [OpenStreetMap tile policy](https://operations.osmfoundation.org/policies/tiles/)

Delivery Plans submits an initial plan for selected requests against the current version. Disruption Center supports volunteer unavailability, urgency changes, directed travel-leg closure or reopening, and release of a booked uncollected reservation. Confirmed requests keep the same operation ID and payload for a retry. The API rejects stale versions. On DynamoDB Local, select **Run or resume locally** after submitting. Cloud workers execute queued operations, and the same tracker polls both modes. The tracker shows the resulting plan, before and after coverage, estimated travel costs, recorded explanations, preserved batch IDs, and each solver's proof status. The audit timeline lists server-recorded inventory changes newest first.

### Manual PowerShell verification

Run this setup from the repository root outside the restricted session. It uses a disposable local table. Keep the generated demo token in the terminal session.

```powershell
Set-Location 'C:\Users\nallu\Downloads\WinterGrid'
docker compose up -d dynamodb
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_TABLE = 'wintergrid-p10-' + [guid]::NewGuid().ToString('N')
.\.venv\Scripts\python.exe scripts/dev.py inventory init
$env:WINTERGRID_DEMO_AUTH = '1'
$token = [guid]::NewGuid().ToString('N')
$env:WINTERGRID_DEMO_TOKENS = @{ $token = @{ role = 'coordinator'; subject = 'local-coordinator' } } | ConvertTo-Json -Compress
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
$api = Start-Process -FilePath $python -ArgumentList @('scripts/dev.py', 'api') -PassThru
$baseUrl = 'http://127.0.0.1:8080/api/v1'
$headers = @{ Authorization = "Bearer $token" }
Start-Sleep -Seconds 2
Invoke-RestMethod "$baseUrl/demo" -Method Post -Headers $headers -ContentType 'application/json' -Body '{"operation_id":"p10-ui-demo","preset":"small","seed":42}'
Start-Process powershell.exe -ArgumentList @('-NoExit', '-Command', 'npm.cmd --prefix frontend run dev')
Set-Clipboard $token
Start-Process 'http://127.0.0.1:5173/#/plans'
```

Connect the clipboard token, select one outstanding request, review and submit, then select **Run or resume locally**. Inspect the published allocations and route sequence. To exercise physical custody before the disruption, run these commands after the initial plan finishes.

```powershell
$snapshot = Invoke-RestMethod "$baseUrl/operations-map" -Headers $headers
$route = $snapshot.routes | Where-Object { $_.commitments.Count -gt 0 } | Select-Object -First 1
$batch = Invoke-RestMethod "$baseUrl/reservations/$($route.commitments[0].batch_id)" -Headers $headers
$collect = @{ operation_id = 'p10-ui-collect'; at = $snapshot.operational_time; expected_batch_version = $batch.version }
Invoke-RestMethod "$baseUrl/reservations/$($batch.id)/collect" -Method Post -Headers $headers -ContentType 'application/json' -Body ($collect | ConvertTo-Json -Compress)
$route.route.volunteer_id
```

In Disruption Center, mark the displayed volunteer unavailable, confirm, then run the operation locally. Inspect the recovery alert, protected batch, before and after measures, and solver outcomes. In Operations Map, toggle the basemap and layers, filter urgency, and select a route using the keyboard inspector. At 1440 px and 390 px widths, check Tab order, focus visibility, Escape and focus restoration, and table scrolling. In Chrome DevTools, capture both sizes under `test-results/`. Simulate offline mode and block `tile.openstreetmap.org` to exercise the fallbacks.

### P10 verification

On Windows, all 24 Vitest tests passed. They covered Leaflet layer construction and interaction callbacks through a test adapter, urgency filtering, ordered route geometry, tile failure handling, status polling, stale responses, solver labels, and recovery alert markup. The production build checked TypeScript and synchronized OpenAPI types. Ruff and pip check passed.

The serial backend run passed all 223 tests in 59.50 seconds with zero skips, using real DynamoDB Local. The API workflow generated a plan, inspected its allocations and routes, collected a booking, submitted a volunteer disruption, polled the operation, confirmed the revised plan's recovery state and protected allocation, then verified fulfilled quantity after delivery. An earlier run hit a P3 `UNKNOWN` with no incumbent in the existing routing CLI regression. The serial rerun passed using the same budgets.

Vite preview served the production build locally. Chrome screenshot attempts at 1440 × 960 and 390 × 844 both exited before rendering. The GPU child process reported access denied. Neither PNG was created. Browser-level accessibility and visual verification remain pending for both P9 and P10.

#### Manual map fallback retest

Install the locked dependencies with `npm.cmd --prefix frontend ci`. Follow the [local preview setup](#p14-browser-verification), generate a plan, and open Operations Map. Select its route, pan or zoom, then use **Hide basemap**. Shelters, warehouses, volunteers, the selected route and its stops, zoom controls, viewport and OpenStreetMap attribution should remain visible. Use **Show basemap** and repeat with `tile.openstreetmap.org` blocked in DevTools. Verify that the tile warning leaves the same operational overlay available.

Click the route line and check for a highlighted stroke without a black rectangle. Tab through the controls and use **Inspect a site or route** to reach the same route details with visible keyboard focus. Sign out and back in at desktop and mobile widths and verify that the account status in the header leaves map controls unobstructed. In DevTools Network, confirm `/favicon.ico` responds successfully and the Leaflet JavaScript and stylesheet come from the frontend origin.

## P11 shelter and volunteer portals

The authenticated shelter and volunteer views use the existing design tokens, forms, dialogs, status badges and route details. Mobile layouts stack the controls and use collapsible sections for requirement edits, shortage reports, receipts, disruptions and assignment history. The coordinator's Portal Oversight workspace lists operational alerts, fulfillment, assigned custody, and recent activity. The backend resolves the subject and enforces access for every mutation. [Portal endpoint contracts](API.md#endpoints)

Shelters can submit or revise requirements, inspect status and expected arrivals, confirm a documented handoff, and report missing units. Physical delivery totals reflect the P5 ledger. The shelter's observed receipt or discrepancy appears independently. Volunteers can inspect their own planned stops and capacity, confirm collection and delivery, request availability changes, and report an assigned disruption. For protected cargo the page displays the recorded recovery state and asks the custodian to coordinate a verified handoff. Volunteer job bookmarks poll a subject-scoped status. In local mode the volunteer can execute an accepted job; a queued environment uses its worker. A stale edit displays the error and can be retried from an updated snapshot.

The P11 browser exercise uses a fresh DynamoDB Local fixture and a local coordinator, shelter and volunteer token. Use the [manual PowerShell setup](#manual-powershell-verification) and provide the identity of each fixture entity in the token map. Open `#/shelters` as the shelter to submit a demand. In the coordinator workspace, plan that request and inspect the assigned volunteer on the manifest. As that volunteer, collect the booking, report an assignment disruption and run the local job. Verify protected cargo in the recovery alert, complete the actual handoff, then return to availability. As the shelter, inspect physical fulfillment and record a receipt. As coordinator, check the custody timeline and inventory reconciliation. Check focus order and dialog dismissal at desktop and mobile widths.

The complete backend run passed 227 tests in 66.71 seconds with zero skips. Tests exercised real DynamoDB Local and verified role and entity isolation, duplicate commands, stale and concurrent updates, invalid delivery transitions, disruption after collection, recovery and verified handoff, shortage and receipt records, and conserved inventory. Vitest passed 27 tests. The TypeScript production build, Ruff, and pip check passed. Vite preview responded locally, and both Chrome screenshot attempts exited before rendering when GPU process startup was denied. P9, P10 and P11 visual and browser-level accessibility acceptance remain pending.

## P12 weather and road visualization

Command Center shows current Delhi model values, freshness, thresholds and attribution. Operations Map labels weather-adjusted urgency and displays the publication provenance for routes. Selected OSRM routes may show an attributed road shape with retrieval time. A dashed route connects planned stops when a shape is unavailable. The map keeps the accessible stop inspector, disabled-route alerts, and OpenStreetMap attribution independent of basemap availability. See the provider guide for manual testing and usage limits. [Provider guide](PROVIDERS.md)

## P13 Analytics workspace

Analytics reads the frozen synthetic benchmark snapshot from the coordinator API and keeps it separate from current inventory reconciliation. Its comparison filters cover allocation and routing, disruption strategies, and fixed-allocation transport sensitivity. It shows planned coverage, fairness, route distance, timings, and statuses, including retained, infeasible, and unsuccessful attempts. [Benchmark methodology](BENCHMARKS.md)

## P14 browser verification

The production preview responded HTTP 200. Headless Chrome at 1440 × 960 and 390 × 844 and Edge at 390 × 844 failed before rendering because their GPU process was denied. P9–P11 visual and browser-level keyboard acceptance remains pending.

### Manual browser workflow evidence

The manual run verified the initial planning retry, basemap toggle with operational overlays preserved, collection of 10 blankets, and protected custody during the disruption. Plan 2 advanced to plan 3, and the coordinator saw the recovery alert. The volunteer verified delivery and returned to available. The shelter recorded receipt of 10 blankets. The final ledger showed 184 available, 0 reserved, 0 in transit, 10 delivered and 194 received, with `inventory_conserved=true`. The manual frontend run passed 33 tests, the production build and npm audit with zero vulnerabilities.

The cleanup shows completed assignments as **Completed** even if the published route was paused. **Unallocated** counts only the units eligible for planning. **Allocated, not delivered** shows current commitments awaiting delivery. **Delivered** shows the delivery ledger quantity. Planned arrival and volunteer delivery confirmation use the scenario clock. The separately displayed shelter receipt timestamp comes from the server's wall clock at confirmation. The receipt can report a lower quantity without changing the inventory ledger.

The broader desktop and mobile screenshot and keyboard checks and a visual retest of the new labels remain pending. The automated suite ran with a deliberately inherited `VITE_API_BASE_URL` and passed using isolated test configuration. Dev and production builds continue to use the configured API origin.

Start Docker Desktop and run this from the repository root in ordinary PowerShell. Use the installed pinned dependencies and free loopback ports 8080 and 4173. The setup uses a fresh DynamoDB Local table and synthetic demo identities.

```powershell
$ErrorActionPreference = 'Stop'
docker compose up -d dynamodb
if ($LASTEXITCODE) { throw 'DynamoDB Local failed to start' }
$env:WINTERGRID_DATABASE_MODE = 'local'
$env:WINTERGRID_DYNAMODB_PORT = if ($env:WINTERGRID_DYNAMODB_PORT) { $env:WINTERGRID_DYNAMODB_PORT } else { '8000' }
$env:WINTERGRID_DYNAMODB_ENDPOINT = "http://127.0.0.1:$($env:WINTERGRID_DYNAMODB_PORT)"
$env:WINTERGRID_DYNAMODB_TABLE = 'wintergrid-p14-ui-' + [guid]::NewGuid().ToString('N')
.\.venv\Scripts\python.exe scripts/dev.py inventory init
if ($LASTEXITCODE) { throw 'Local inventory initialization failed' }
$env:WINTERGRID_CORS_ORIGINS = 'http://127.0.0.1:4173'
$env:WINTERGRID_DEMO_AUTH = '1'
$env:WINTERGRID_OPEN_METEO = '0'
$env:WINTERGRID_OSRM_DEMO = '0'
$coordinator = [guid]::NewGuid().ToString('N')
$shelter = [guid]::NewGuid().ToString('N')
$volunteers = @{}
$accounts = @{
  $coordinator = @{ role = 'coordinator'; subject = 'local-coordinator' }
  $shelter = @{ role = 'shelter'; subject = 'shelter-001' }
}
1..5 | ForEach-Object {
  $id = 'volunteer-{0:D3}' -f $_
  $volunteers[$id] = [guid]::NewGuid().ToString('N')
  $accounts[$volunteers[$id]] = @{ role = 'volunteer'; subject = $id }
}
$env:WINTERGRID_DEMO_TOKENS = $accounts | ConvertTo-Json -Compress -Depth 4
$python = (Resolve-Path '.venv\Scripts\python.exe').Path
$baseUrl = 'http://127.0.0.1:8080/api/v1'
$preview = 'http://127.0.0.1:4173'
$headers = @{ Authorization = "Bearer $coordinator" }
function Wait-LocalHttp([string]$Uri) {
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            Invoke-WebRequest -Uri $Uri -UseBasicParsing -TimeoutSec 2 | Out-Null
            return
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    throw "Local service did not respond at $Uri"
}
$apiProcess = Start-Process -FilePath $python -WorkingDirectory (Resolve-Path 'backend').Path -ArgumentList @('-m','wintergrid.server') -WindowStyle Hidden -PassThru
Wait-LocalHttp "$baseUrl/ready"
Invoke-RestMethod "$baseUrl/demo" -Method Post -ContentType 'application/json' -Headers $headers -Body '{"operation_id":"p14-ui-demo","preset":"small","seed":42}'
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8080'
npm.cmd --prefix frontend run build
if ($LASTEXITCODE) { throw 'Production frontend build failed' }
$node = (Get-Command node).Source
$previewProcess = Start-Process -FilePath $node -WorkingDirectory (Resolve-Path 'frontend').Path -ArgumentList @('node_modules/vite/bin/vite.js','preview','--host','127.0.0.1','--port','4173','--strictPort') -WindowStyle Hidden -PassThru
Wait-LocalHttp $preview
Set-Clipboard $coordinator
Start-Process "$preview/#/command"
```

For each sign-in, select **Sign in**, paste the issued token, and select the matching **Workspace view**. The session is per tab and clears on reload. When switching identities in the same tab, sign out first.

1. **P9.** Use the coordinator session at `#/command`. Check the synthetic label, navigation, visible focus, the skip link, sign-out confirmation and focus restoration. At 390 px, open the navigation sheet with the keyboard, dismiss it with Escape and check that the page fits horizontally. Use a separate tab with an invalid token to verify the access error. Use DevTools Offline to check the offline state, then restore the connection.
2. **P10.** Use `#/plans` to generate a plan for an outstanding request at `shelter-001`. Use **Run or resume locally**, wait for the recorded operation result, and inspect its routes at `#/map`. Verify stop ordering, capacity, estimates, urgency filters, keyboard location selection, OSM attribution and the fallback with tiles blocked. Follow the [custody and disruption exercise](#manual-powershell-verification) to confirm the protected booking, revised plan, recovery alert and audit entry. The setup above already defines `$baseUrl` and `$headers`.
3. **P11.** Stop the local services you started with `$apiProcess, $previewProcess | Stop-Process` and repeat setup to get a fresh fixture. Sign in as the shelter with `$shelter` at `#/shelters`, submit or revise a requirement, and record its ID. In the coordinator session plan that request and note the assigned volunteer ID. Use the token commands below and complete the [portal workflow](#p11-shelter-and-volunteer-portals) through collection, volunteer disruption, protected recovery, handoff and shelter receipt. Verify that **Portal Oversight** and inventory show the same custody and fulfillment as the portals.

```powershell
Set-Clipboard $shelter
Start-Process "$preview/#/shelters"
```

After the coordinator plans the shelter request, use the assigned ID shown on the manifest.

```powershell
$assignedVolunteerId = Read-Host 'Assigned volunteer ID'
if (-not $volunteers.ContainsKey($assignedVolunteerId)) { throw 'Unknown demo volunteer' }
Set-Clipboard $volunteers[$assignedVolunteerId]
Start-Process "$preview/#/volunteers"
```

After the handoff and receipt, check final reconciliation in the coordinator API and clear the clipboard.

```powershell
Invoke-RestMethod "$baseUrl/metrics" -Headers $headers | ConvertTo-Json -Depth 12
Set-Clipboard ''
```

Capture the authenticated Command Center, Operations Map, Shelter and Volunteer screens at **1440 × 960** and **390 × 844** with DevTools device emulation. Save the captures and keyboard observations under `test-results/`. Keep demo tokens out of the captures.

### Retest initial planning after a failed operation

Run the [local API and production preview setup](#p14-browser-verification) from the repository root, using a fresh table. To reproduce the failed-first-attempt condition deterministically, run these commands in the same PowerShell session. They briefly set the allocation budget to zero on the local API and then restart it with the default budget. Both processes use the same DynamoDB Local table.

```powershell
function Restart-LocalPlanningApi([string]$AllocationSeconds) {
    Stop-Process -Id $script:apiProcess.Id
    $env:WINTERGRID_API_ALLOCATION_SECONDS = $AllocationSeconds
    $script:apiProcess = Start-Process -FilePath $python -WorkingDirectory (Resolve-Path 'backend').Path -ArgumentList @('-m','wintergrid.server') -WindowStyle Hidden -PassThru
    Wait-LocalHttp "$baseUrl/ready"
}
Restart-LocalPlanningApi '0'
try {
    $snapshot = Invoke-RestMethod "$baseUrl/operations-map" -Headers $headers
    if ($snapshot.plan.version -ne 1) { throw 'Use a fresh synthetic fixture' }
    $firstId = [guid]::NewGuid().ToString()
    $firstBody = @{
        operation_id = $firstId
        expected_plan_version = $snapshot.plan.version
        demand_ids = @('demand-0001', 'demand-0004', 'demand-0014')
    } | ConvertTo-Json -Compress
    Invoke-RestMethod "$baseUrl/plans" -Method Post -Headers $headers -ContentType 'application/json' -Body $firstBody | Out-Null
    $first = Invoke-RestMethod "$baseUrl/operations/$firstId/run" -Method Post -Headers $headers
    if ($first.status -ne 'failed' -or $first.result.allocation_status -ne 'UNKNOWN' -or $first.result.new_version -ne 1) {
        throw 'Expected a failed initial allocation with plan version 1 retained'
    }
} finally {
    Restart-LocalPlanningApi '3'
}
Set-Clipboard $coordinator
Start-Process "$preview/#/plans"
```

Sign in as coordinator and select only **Shelter 001 · Blanket**. Choose **Review plan request**, **Confirm submission**, and **Run or resume locally**. The submission creates a new operation ID. Expect **Succeeded**, plan version **1 → 2**, **Before and after initial planning**, and coverage **0 → 10** of **178** units across the scenario. Confirm the route and its reserved 10 blankets in Operations Map. The API still returns the original failed operation when polled by its ID.

### Browser screenshots after dependency remediation

First apply the [patched dependency commands](SECURITY.md#manual-powershell-remediation) and start the [local API and production preview](#p14-browser-verification). Then run this from the repository root in ordinary PowerShell with Chrome installed:

```powershell
$chrome = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) |
    Where-Object { $_ } |
    ForEach-Object { Join-Path $_ 'Google\Chrome\Application\chrome.exe' } |
    Where-Object { Test-Path -LiteralPath $_ } |
    Select-Object -First 1
if (-not $chrome) { throw 'Chrome executable not found' }
$browserOutput = 'test-results/p14-patched-browser-' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $browserOutput | Out-Null
$browserOutput = (Resolve-Path $browserOutput).Path
foreach ($viewport in @('1440,960', '390,844')) {
    $name = $viewport.Replace(',', 'x')
    $png = Join-Path $browserOutput "$name.png"
    $profile = Join-Path $browserOutput "profile-$name"
    $capture = Start-Process -FilePath $chrome -Wait -PassThru -WindowStyle Hidden -ArgumentList @(
        '--headless', '--no-first-run', "--user-data-dir=`"$profile`"", "--window-size=$viewport",
        "--screenshot=`"$png`"", '--timeout=10000', 'http://127.0.0.1:4173/#/command'
    )
    if ($capture.ExitCode -or -not (Test-Path -LiteralPath $png)) { throw "Screenshot failed at $viewport" }
}
```

These screenshots cover the signed-out shell. Use the local demo identities from the preview setup for the authenticated [map and planning exercise](#manual-powershell-verification) and [portal exercise](#p11-shelter-and-volunteer-portals). Repeat at both widths and capture the coordinator map, shelter portal and volunteer portal. Use Tab and Shift+Tab to verify focus order, Escape to dismiss dialogs, and verify focus returns to the control that opened each dialog. Browser acceptance remains pending.
