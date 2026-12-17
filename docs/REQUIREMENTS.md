# Requirements

WinterGrid supports winter relief coordination in Delhi. The project deadline is December 20, 2026. The following are project-wide acceptance criteria.

| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| R1 | Urgency-aware allocation | Given constrained stock and competing requests, the configured priority policy directs supply and records unmet demand. |
| R2 | Capacity-constrained delivery routes | Each dispatched route stays within available vehicle capacity. Unreachable or infeasible stops are explicit. |
| R3 | Atomic inventory reservations | Competing requests cannot oversell available stock. Multi-item reservations succeed atomically, and retries are idempotent. |
| R4 | Disruption-aware replanning | Relevant disruptions trigger a versioned update, preserve completed deliveries, and handle duplicate or out-of-order events. |
| R5 | Deterministic explanations | Canonical input, rules, and solver settings reproduce ordered decisions and reason codes, including shortages and dropped stops. |
| R6 | Interactive coordinator dashboard | Coordinators can inspect requests, stock, plans, disruptions, and explanations, with routes shown on a map when available. |
| R7 | Shelter and volunteer workflows | Shelters submit and update demand and confirm receipt. Volunteers acknowledge assignments and report progress. Each role has explicit allowed state transitions. |
| R8 | Reproducible benchmarks | Versioned seeds and scenario definitions drive both optimizers and baselines under identical constraints. Reports include urgency-weighted fulfillment, route cost, runtime, unserved demand, and recovery measures. |
| R9 | AWS integration | A SAM template wires API Gateway and EventBridge to Lambda handlers and DynamoDB, with least-privilege access and validation that can run locally. |
| R10 | Local development mode | Windows and Linux can run the project without AWS credentials, paid services, or external live feeds, using DynamoDB Local and deterministic fixtures. |

Synthetic scenarios must be visibly labeled. Real external data requires provenance, timestamps, and applicable attribution. Benchmarks and test reports must come from measured runs. Secrets and sensitive operational data stay outside the repository. Use one backend and one frontend, with no LLM dependencies.
