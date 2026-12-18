# WinterGrid

WinterGrid is an event-driven logistics and resource optimization platform for winter relief coordinators in Delhi. The project deadline is **December 20, 2026**. The local API supports synthetic planning, reservations, and disruption replanning. [API setup and contract](docs/API.md)

## Prerequisites

- Python 3.11 and Git
- Node.js 26 with npm for CI parity. Node.js 22.12+ within 22.x and Node.js 24 also satisfy the frontend engine range.
- A running Docker engine with Compose v2 or newer, plus AWS CLI v2, for the optional DynamoDB Local check. [AWS CLI installation](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)

## Set up and run

From the repository root, install the pinned dependencies. Setup creates `.venv` and runs `npm ci`.

| Task | Windows PowerShell | Linux |
| --- | --- | --- |
| Install dependencies | `py -3.11 scripts/dev.py setup` | `python3.11 scripts/dev.py setup` |
| Start the API | `py -3.11 scripts/dev.py api` | `python3.11 scripts/dev.py api` |
| Start the frontend | `py -3.11 scripts/dev.py web` | `python3.11 scripts/dev.py web` |
| Run lint, dependency and smoke checks, and production build | `py -3.11 scripts/dev.py check` | `python3.11 scripts/dev.py check` |

If the Windows launcher cannot discover Python 3.11, invoke its `python.exe` directly in place of `py -3.11`. Run the API and frontend in separate terminals. Open <http://127.0.0.1:5173> to see the API connection status. Vite proxies `/api/health` to the local backend at <http://127.0.0.1:8080/api/health>. Press Ctrl+C to stop either process. The production build is written to `frontend/dist`.

## DynamoDB Local

```sh
docker compose config --quiet
docker compose up -d dynamodb
```

Once the container starts, run `py -3.11 scripts/dev.py db-check` on Windows or `python3.11 scripts/dev.py db-check` on Linux. A successful clean start reports an empty `TableNames` list. The probe uses loopback and dummy credentials. The database is in memory, so its contents disappear when the container stops. The P0 health endpoint works independently of the emulator. [AWS DynamoDB Local setup](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.DownloadingAndRunning.html)

For a different host port, copy `.env.example` to `.env`, set `WINTERGRID_DYNAMODB_PORT`, and pass that number to `db-check --port`. Stop the container with `docker compose down`.

## Project docs

- [Current state](docs/STATE.md) and [development log](DEVELOPMENT_LOG.md)
- [Requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md), and [architecture](docs/ARCHITECTURE.md)
- [Backend REST API](docs/API.md) and [OpenAPI contract](docs/openapi.json)
- [Decisions](docs/DECISIONS.md) and [testing](docs/TESTING.md)
- [Synthetic datasets and generator CLI](docs/DATASETS.md)
- [Resource allocation formulation and CLI](docs/OPTIMIZATION.md)
- [Delivery routing formulation, CLI, and comparisons](docs/ROUTING.md)
- [Atomic inventory, DynamoDB Local setup, and contention results](docs/INVENTORY.md)
