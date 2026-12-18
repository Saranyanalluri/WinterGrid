# Weather and road data

Both providers are opt-in and off by default. Ordinary development, benchmarks, and tests run without provider traffic. The demo sites, requests, stock, and assignments remain synthetic. Provider outputs are weather model estimates and road-network estimates for those sites. Neither represents shelter observations, traffic measurements, GPS tracks, or completed trips.

## Enable locally

Initialize a synthetic small scenario as coordinator. Set the following process environment variables before starting the existing API. Restart the process after changes.

| Environment variable | Default | Effect |
| --- | --- | --- |
| `WINTERGRID_OPEN_METEO` | `0` | Set to `1` for a manual request for current weather at the fixed Delhi reference point (28.6139° N, 77.2090° E). |
| `WINTERGRID_OSRM_DEMO` | `0` | Set to `1` for manual FOSSGIS OSRM Table and Route requests. At most 24 sites or 24 stops per request. |
| `WINTERGRID_COLD_THRESHOLD_C` | `5` | Apparent temperature in °C at or below which the urgency rule applies. |
| `WINTERGRID_COLD_URGENCY_STEPS` | `1` | Add 0, 1 or 2 levels from low through critical. Critical is the maximum. |

In Command Center, refresh weather or the road matrix. The cards show status and timestamps. Workspace Refresh reloads the current effective urgency display. Generate a plan or submit a supported replanning request to use eligible cached inputs. A refresh by itself has no effect on actions, custody or the current plan version. To see a road shape, select an OSRM-based route in Operations Map and use **Load road shape**. The map connects the stop coordinates with dashed lines whenever road geometry is unavailable.

## Usage restrictions

- The free Open-Meteo endpoint is for non-commercial use. Its published limits are fewer than 10,000 calls per day, 5,000 per hour, and 600 per minute. Attribution is required under CC BY 4.0. WinterGrid identifies Open-Meteo and applies a shared 30-second minimum interval between weather requests. [Open-Meteo terms](https://open-meteo.com/en/terms)
- FOSSGIS requires an identifying user agent, visible OpenStreetMap attribution, a link to report map problems, at most one request per second and no heavy use or scraping. It logs coordinates and offers no availability guarantee. WinterGrid shares a two-second minimum interval across Table and Route. It sends only synthetic coordinates and requests on explicit coordinator action. Medium and large scenarios stay offline. Keep the public service disabled for bulk benchmarks and sustained workloads. Instances sharing egress must collectively meet provider limits. [FOSSGIS routing service usage policy](https://routing.openstreetmap.de/about.html)
- Table returns directed estimates in metres and seconds. A pair of null costs means no route. Route provides the optional ordered-stop GeoJSON LineString. OpenStreetMap attribution and the map correction link remain visible when map tiles fail. [OSRM API reference](https://project-osrm.org/docs/v5.24.0/api/)

## Cache, validation and planner behavior

The DynamoDB table uses `provider#` records for a fixed-point weather observation, a directed road matrix keyed by ordered site IDs and coordinates, route shapes keyed by ordered stop coordinates and matrix retrieval time, and a conditional request permit for each provider. Separate workers on the same table contend for the same permit. A bounded in-flight lease prevents overlapping outbound calls. A cooldown begins when the provider attempt finishes. If the process stops before recording cooldown, the lease expires after 60 seconds. A weather cache entry lasts at most 30 minutes after retrieval or until the model timestamp is two hours old, whichever is earlier. A road matrix or shape lasts 24 hours. A shape is served only while the plan's original matrix is also fresh. Stored expiry is enforced on reads. Physical retention is separate. Expired weather and matrix provenance can appear as stale in the interface. Only fresh inputs are used for new solving.

Payload validation covers finite numeric ranges, weather units, grid location and UTC model time, matrix shape and diagonal, consistent null reachability, waypoint snapping within 1 km, and bounded geometry. Road costs are rounded up to integer metres and seconds. A null direct leg remains blocked in routing and is excluded from direct allocation arcs. Missing, disabled, expired, or rejected matrices use fixture Haversine distances and constant-speed time estimates. Haversine is an offline planning fallback for the full matrix. OSRM geometry is a visualization of the planned stop order. The Table response supplies OR-Tools' cost and time constraints. Shapes can differ from the Table estimate because the road graph may change or the multi-stop route chooses different snapped paths.

The weather rule uses one model snapshot across the scenario and adjusts the planner's urgency input. The original demand and its version remain intact, as do vehicle capacity and delivery windows. New routes persist their cost basis and matrix retrieval time. Existing immutable routes retain their basis; manual travel adjustments on a route use a mixed-matrix label. A newly unreachable protected route is disabled with an explicit recovery alert during replanning, and custody remains recorded against the original booking. Weather and road refreshes write provider records only. Reservation and publication transactions still enforce stock conservation and protect deliveries.

The backend builds requests from two fixed HTTPS host and path pairs. There are no caller-supplied URLs, redirects, proxy discovery or attached authorization headers. Public DNS answers are checked before connecting directly to an inspected numeric IP with TLS verification against the original hostname. Responses have size and time budgets. An eligible transient OSRM failure can retry once after the interval. A 429 or invalid response is never retried. Weather requests have one attempt per refresh. The map and planner only read the cache.

## Verification scope

Tests substitute deterministic weather and OSRM response bodies. They exercise validation, persistent repository keys and permits, stale fallback, urgency, road-matrix planning, shape display contracts, and custody and stock reconciliation after a directed leg becomes unreachable. The API workflow is parameterized for the in-memory repository and real DynamoDB Local.

Windows, Python 3.11.9 and Node.js 26.15.0. The complete collection returned 207 passed and 39 DynamoDB-dependent skips in 70.81 s using a fresh project-local `--basetemp`. Ruff, pip check, Vitest 29/29 and the TypeScript/Vite production build passed. An explicitly enabled run of the P12 DynamoDB case failed while boto3 tried to create the table at `127.0.0.1:8000`. Docker Compose could not access the engine pipe and WSL distro enumeration returned access denied.

Direct HTTPS probes to both provider hosts failed to connect on port 443. An additional probe using the real adapter returned `unavailable` for both providers. Open-Meteo made one attempt and OSRM made two. Each socket attempt raised `PermissionError`. Provider-response validation and planner behavior were verified against fixtures.

Run the DynamoDB cases from a PowerShell session with Docker Desktop running.

```powershell
docker compose up -d dynamodb
$env:WINTERGRID_RUN_DYNAMODB_TESTS = '1'
$pytestP12 = 'test-results/p12-' + [guid]::NewGuid().ToString('N')
.\.venv\Scripts\python.exe -m pytest -q -rs --basetemp=$pytestP12
```

### Verification after DynamoDB Local restart

On Windows with Python 3.11.9, the full command above ran with `WINTERGRID_DATABASE_MODE=local`, `WINTERGRID_DYNAMODB_ENDPOINT=http://127.0.0.1:8000`, and a fresh Git-ignored test directory. All 246 backend tests passed in 76.40 s with zero skips, including the 39 DynamoDB Local cases. The P12 API case used provider response fixtures and real DynamoDB writes to verify the matrix and route geometry cache, shared rate limiting, stale fallback, recovery, and inventory conservation. An independent real-DynamoDB cache probe wrote a validated weather fixture, read it through a new boto3 repository client, confirmed it suppressed a provider request, and then confirmed its planning expiry while provenance remained readable.

The live smoke used the actual HTTPS adapter on seed-42 synthetic inputs, with a 20-second outer budget per provider. Open-Meteo returned `unavailable` after one socket `PermissionError` (0.092 s). OSRM returned `unavailable` after two socket `PermissionError` results (0.035 s and 0.024 s, exclusive of the retry delay). Neither produced a validated live cache entry. The DynamoDB probe used a fixture response.
