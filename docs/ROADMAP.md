# Roadmap

Target deadline **December 20, 2026**. This is the project sequence. [STATE](STATE.md) tracks execution and blockers.

| Phase | Deliverable | Exit evidence |
| --- | --- | --- |
| P0 | Repository, local development scaffold, CI, smoke checks, documentation | Clean setup, backend and frontend smoke checks, build, lint, dependency verification, and DynamoDB Local probe when available |
| P1 | Domain contracts for shelters, requests, items, stock, vehicles, volunteers, and versioned events | Valid and invalid fixture tests cover invariants, units, and event identity |
| P2 | Seeded synthetic Delhi scenarios and provenance metadata | Same seed and fixture version reproduce inputs, with synthetic data visibly labeled |
| P3 | Urgency-aware allocation, three baselines, and OR-Tools CP-SAT allocation | Independently validated plans, exhaustive tiny-instance oracle, and seeded comparisons |
| P4 | Atomic inventory reservation, release, and fulfillment | Concurrent and replay tests prove all-or-nothing updates and no oversubscription |
| P5 | DynamoDB repository, local bootstrap, and fixture loading | Local integration checks for repository behavior and repeatable seed/reset |
| P6 | Travel matrix interface, fixture matrices, and OSRM adapter | Deterministic local matrices, handling of unreachable pairs, and a bounded adapter check |
| P7 | Capacity-constrained routing and nearest-feasible baseline | Route tests enforce load bounds and expose stops that cannot be served |
| P8 | Plan orchestration with versioned snapshots and deterministic reason codes | Replayed inputs reproduce canonical explanation records and audit fields |
| P9 | Disruption ingestion, manual events, and Open-Meteo adapter | Duplicate, stale, and provider-failure cases verified with recorded fixtures |
| P10 | Dynamic replanning with dispatch state and plan version checks | Scenario replay preserves completed work and rejects stale updates |
| P11 | Coordinator dashboard using React and Leaflet/OpenStreetMap | Interactive plan, map, inventory, and disruption views with offline fallback |
| P12 | Shelter workflow | Request, revised demand, and receipt work through the UI and API |
| P13 | Volunteer workflow | Assignment, acknowledgement, and delivery status enforce valid transitions |
| P14 | Reproducible benchmark suite | Versioned inputs and commands report baseline and optimizer metrics from actual runs |
| P15 | AWS SAM integration for API Gateway, Lambda, EventBridge, and DynamoDB | SAM validation and local invocation cover API and event paths, with documented cloud resource wiring |
| P16 | End-to-end testing and handoff | Playwright local scenarios, setup validation on both platforms, benchmark artifacts, and known limitations |
