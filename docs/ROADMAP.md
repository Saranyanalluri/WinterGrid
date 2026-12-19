# Roadmap

Target deadline **December 20, 2026**. This is the project sequence. [STATE](STATE.md) tracks execution and blockers.

| Phase | Deliverable | Exit evidence |
| --- | --- | --- |
| P0 | Repository, local development scaffold, CI, smoke checks, documentation | Clean setup, backend and frontend smoke checks, build, lint, dependency verification, and DynamoDB Local probe when available |
| P1 | Domain contracts for shelters, requests, items, stock, vehicles, volunteers, and versioned events | Valid and invalid fixture tests cover invariants, units, and event identity |
| P2 | Seeded synthetic Delhi scenarios and provenance metadata | Same seed and fixture version reproduce inputs, with synthetic data visibly labeled |
| P3 | Urgency-aware allocation, three baselines, and OR-Tools CP-SAT allocation | Independently validated plans, exhaustive tiny-instance oracle, and seeded comparisons |
| P4 | Capacity-constrained pickup and delivery routing with OR-Tools RoutingModel and three baselines | Independently replayed routes, explicit unassigned quantities, and seeded comparisons |
| P5 | DynamoDB repository, atomic inventory reservation, expiration, release, and fulfillment | Real local integration, contention reconciliation, and durable idempotency and audit tests |
| P6 | Disruption-aware incremental replanning and atomic plan publication | DynamoDB Local replay, stale-version rejection, preservation of collected and delivered work, and comparisons with full and static baselines |
| P7 | Versioned FastAPI REST API, role-scoped queries, and durable operation execution | Exported API contract and DynamoDB Local verification of the reservation and disruption workflow |
| P8 | SAM infrastructure, asynchronous operation dispatch and recovery, and Amplify build configuration | Local handler replay and recovery, SAM validation, native Linux image verification, and measured artifact sizes |
| P9 | Frontend UI/UX foundation and typed API integration | Responsive shell and navigation, read-only operational views, session handling, and operation-status polling |
| P10 | Interactive dashboard, Operations Map, and disruption controls | Manual browser planning retry and basemap toggle with overlay preservation passed. Coordinator recovery alert and plan 2 → 3 observed. Full browser visual and keyboard checklist remains open. |
| P11 | Shelter and volunteer portals and coordinator oversight | Manual browser collection, protected handoff, availability restoration, receipt and inventory reconciliation passed. Full browser visual and keyboard checklist remains open. |
| P12 | Optional weather and road integrations, persistent cache, and provenance visualization | Fixture-driven provider, OR-Tools and recovery checks passed against DynamoDB Local. All 246 backend tests passed. Bounded live-provider attempts were blocked by outbound socket permissions. [P12 verification](PROVIDERS.md#verification-scope) |
| P13 | Comparative synthetic benchmarking and Analytics workspace | Frozen paired allocation, routing and disruption comparisons with validated plans, preserved unfavorable runs, and reproducible raw exports and charts |
| P14 | Security and production readiness | Local release verification complete. SAM BuildKit image and native checks passed, Linux integration passed 20/20, and paired scans and manual dependency audits are recorded. Broader browser checklist and confirmation of the final labels remain open. [Release evidence](SECURITY.md#p14-final-predeployment-evidence) · [Reliability](RELIABILITY.md) · [Browser checklist](FRONTEND.md#p14-browser-verification) |
| P15 | Authorized AWS environment activation and deployment verification | Hosted deployment unverified. The AWS account had 10 unreserved Lambda slots. The v1.0.0 hackathon release uses the verified local demo and SAM Local. [Submission](HACKATHON_SUBMISSION.md) |
| P16 | End-to-end testing, volunteer workflow hardening, and handoff | Playwright local scenarios, assignment acknowledgement and delivery retry verification, setup validation on both platforms, benchmark artifacts, and known limitations |
