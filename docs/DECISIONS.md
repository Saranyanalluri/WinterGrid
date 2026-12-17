# Decisions

| ID | Status | Decision and rationale |
| --- | --- | --- |
| D01 | Accepted | Use a Pydantic model and Python's standard-library HTTP server for the single P0 endpoint. The server binds to loopback and is a development entry point. |
| D02 | Accepted | Use React, TypeScript, Vite, and Tailwind with Vitest for the P0 frontend. Pin direct versions and lock transitive versions. Add Playwright and Leaflet alongside their first features. |
| D03 | Accepted | Use one Python launcher for Windows and Linux. Pin Pydantic, Pytest, Ruff, and their P0 dependencies. Add OR-Tools and the AWS SDK when the relevant implementation phases use them. |
| D04 | Accepted | Pin DynamoDB Local to 2.6.1, run it in memory, and bind the host port to loopback. Use a separate, read-only AWS CLI connectivity probe with dummy credentials. [Image tags](https://hub.docker.com/r/amazon/dynamodb-local/tags) |
| D05 | Planned | Keep one backend and one frontend. Use explicit application boundaries so local transport and AWS Lambda share business logic. |
| D06 | Planned | Make synthetic fixtures the default for local workflows and benchmarks. Record real source provenance independently and make live adapters optional locally. |
| D07 | Accepted | Model P1 state as frozen Pydantic snapshots. Supply IDs and clocks explicitly, normalize timestamps to UTC, and require expected versions for commands. Allocation amounts use integer catalog units. Route capacity uses integer grams. |
| D08 | Accepted | Derive all four inventory buckets from receipts and reservation history. Keep terminal reservation records and released allocation IDs so commands can reject repeats. Couple delivery and inventory transitions as one pure operation, with transactional persistence scheduled for later phases. |
| D09 | Accepted | Use a discriminated Pydantic event union with schema version 1. Event identity and correlation travel with each payload. Event deduplication and stream-level version checks belong to the future event consumer. |
| D10 | Accepted | Wrap P1 snapshots with P2 fixture metadata, urgency deadlines, and a future event timeline. Version the JSON envelope and record the seed, configuration, fixed UTC baseline, and synthetic provenance. Use UTF-8 JSON with LF line endings for byte-for-byte fixture regeneration across platforms. |
| D11 | Accepted | Compute distances offline with Haversine and label durations as constant-speed estimates. Verify the satisfiable fixture with a direct-trip check and encode intentionally infeasible cases through stock and vehicle constraints. Represent concurrent reservation pressure as independent attempts against one snapshot version. |
| D12 | Accepted | Deliver allocation in P3 and move the previously scheduled DynamoDB repository and fixture bootstrap to P5. Allocation reads domain snapshots and produces proposed allocations with no persistence dependencies. |
| D13 | Accepted | Use four CP-SAT stages with independently scored integer objectives and equality locks only after proven optima. Fairness is the summed minimum coverage among comparable urgency/resource groups. Canonically ordered arc ranks and a single seeded solver worker resolve ties repeatably on completed runs. |
| D14 | Accepted | Pin OR-Tools and its dependencies as an optimization extra. The CLI reports an unavailable solver explicitly and can still export the separately labeled validated baselines. Allocation distance is measured in resource-unit-metres. |
