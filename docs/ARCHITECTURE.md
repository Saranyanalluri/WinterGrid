# Architecture

## Implemented in P0

```mermaid
flowchart LR
    Browser -->|"port 5173"| Vite["Vite + React"]
    Vite -->|"/api/health"| API["Python HTTP API on :8080"]
    CLI["Optional local AWS CLI probe"] -->|ListTables| DB["DynamoDB Local on :8000"]
```

The API serializes a Pydantic health model. The React landing page shows whether the API responds with the expected payload. Vite handles the local same-origin proxy. Compose binds DynamoDB Local to loopback and runs it in memory.

## Planned system

One Python backend will own validation, allocation, routing, reservation, and replanning. Transport adapters will invoke the same application logic from local HTTP and AWS Lambda. The React dashboard will serve coordinator, shelter, and volunteer workflows. OR-Tools will handle optimization. Leaflet and OpenStreetMap will support map views, and OSRM and Open-Meteo will sit behind replaceable adapters. Deterministic fixtures will support local runs without external data calls.

Shelter requests, inventory changes, volunteer updates, and disruptions will reach application handlers as versioned events. DynamoDB will persist inventory, reservations, request state, and plan versions. Conditional transactions will reserve stock and guard writes. EventBridge in AWS will route events to Lambda, while local replay will exercise the same handlers. Decisions will record their input version, rule or solver version, and stable reason codes so plans can be audited and replayed.

Treat external datasets, synthetic scenario inputs, and application records as distinct sources with explicit provenance. AWS SAM will define resource wiring for API Gateway, Lambda, EventBridge, and DynamoDB in P15.
