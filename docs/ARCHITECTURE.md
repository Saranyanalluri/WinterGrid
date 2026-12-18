# Architecture

## Implemented in P0

```mermaid
flowchart LR
    Browser -->|"port 5173"| Vite["Vite + React"]
    Vite -->|"/api/health"| API["Python HTTP API on :8080"]
    CLI["Optional local AWS CLI probe"] -->|ListTables| DB["DynamoDB Local on :8000"]
```

The API serializes a Pydantic health model. The React landing page shows whether the API responds with the expected payload. Vite handles the local same-origin proxy. Compose binds DynamoDB Local to loopback and runs it in memory.

## Implemented in P7

FastAPI exposes versioned routes and the original health response. The HTTP layer owns authentication, role checks, validation, pagination, correlation IDs, and error contracts. Application services compose P5 inventory and P6 planning. The P5 repository persists synthetic scenario initialization, job claims and results, inventory, immutable plans, and event receipts in DynamoDB. The operation runner uses a conditional lease and durable P6 replay to recover after an interrupted worker. AWS transport and identity infrastructure remain future phases. [API contracts](API.md)

## Implemented in P8

API Gateway authenticates OIDC access tokens and passes the verified principal to the FastAPI Lambda. The API stores an optimization job before publishing an EventBridge request. A private worker acquires the existing conditional lease and invokes P6. A separate scheduled function queries the DynamoDB recovery index and republishes due jobs. DynamoDB remains authoritative for event replay, inventory changes and plan publication. CloudWatch alarms monitor failures, with EventBridge and Lambda failure deliveries sent to SQS. SAM defines these resources and Amplify configuration provides the frontend build with an environment-specific API URL. [Infrastructure and verification](AWS.md)

## Planned system

One Python backend will own validation, allocation, routing, reservation, and replanning. Transport adapters will invoke the same application logic from local HTTP and AWS Lambda. The React dashboard will serve coordinator, shelter, and volunteer workflows. OR-Tools will handle optimization. Leaflet and OpenStreetMap will support map views, and OSRM and Open-Meteo will sit behind replaceable adapters. Deterministic fixtures will support local runs without external data calls.

Shelter requests, inventory changes, volunteer updates, and disruptions will reach application handlers as versioned events. DynamoDB will persist inventory, reservations, request state, and plan versions. Conditional transactions will reserve stock and guard writes. EventBridge in AWS will route events to Lambda, while local replay will exercise the same handlers. Decisions will record their input version, rule or solver version, and stable reason codes so plans can be audited and replayed.

Treat external datasets, synthetic scenario inputs, and application records as distinct sources with explicit provenance. P15 covers activation and environment verification when authorized.

## Implemented in P12

A coordinator can refresh allowlisted public providers through FastAPI. The DynamoDB repository stores validated cache entries and conditionally grants provider request permits. Allocation and routing take a fixed cache snapshot at the start of a planning operation. Route and plan records retain their input provenance. React renders model timestamps, effective urgency, route estimates, and optional ordered-stop OSRM geometry. Offline development uses the existing synthetic travel matrix. [Provider architecture and verification](PROVIDERS.md)
