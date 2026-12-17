# Domain contracts

P1 lives under `backend/wintergrid/domain/`. It validates logistics decisions against supplied snapshots. Command methods return new frozen Pydantic snapshots and take explicit timestamps and expected versions. The caller supplies the current snapshots. Persistence, cross-process concurrency, event deduplication, provider ingestion, and optimization are later phases.

## Identity, time, and units

IDs are caller-assigned, stable, lowercase strings of 1–64 ASCII letters, digits, underscores, or hyphens. The first character is a letter or digit. Entity IDs and event IDs must be unique within their respective namespaces. Timestamps require an explicit offset and normalize to UTC. Aggregate versions start at 1 and advance once per accepted command. Stale versions raise `StaleVersionError`. Commands reject timestamps earlier than the snapshot's last update. Use Pydantic validation to load snapshots, and use domain commands to change them.

Resource amounts are nonnegative integers in the catalog resource's unit. Allocations, receipts, and physical cargo use strictly positive amounts. Units are `item`, `kit`, and `pack`. Mass and capacity are positive integer grams. Coordinates are decimal degrees. Use a new resource ID when the unit or grams per unit changes.

## Models

| Model | Role |
| --- | --- |
| `Shelter` | Versioned site with ID, name, and location. |
| `CollectionCenter` | Versioned stock origin with ID, name, and location. |
| `ResourceType` | Immutable catalog entry with one counting unit and grams per unit. |
| `ResourceDemand` | Versioned request for one resource and shelter. Active allocation quantities reduce outstanding demand. |
| `Allocation` | Immutable positive commitment from one center against one demand. |
| `Inventory` | Versioned ledger for one center and resource, with cumulative receipts and reservation records. |
| `Reservation` | Versioned commitment of one allocation against one inventory ledger. |
| `Volunteer` | Versioned availability and at most one active delivery ID. |
| `Vehicle` | Versioned vehicle with capacity in grams. |
| `Delivery` | Versioned movement for one reservation and allocation. Its resource catalog snapshot determines cargo mass. |
| `DeliveryRoute` | Immutable, ordered manifest and vehicle snapshot. Total cargo mass must fit the associated vehicle. |
| `OptimizationPlan` | Versioned plan with route manifests and a plan lifecycle. |
| `DisruptionEvent` | Versioned event contract for a disruption with observation time and provenance. |

A demand rejects allocations for the wrong request, shelter, or resource, duplicate allocation IDs, and commitments above its requested quantity. Reducing requested quantity is valid down to the outstanding commitment total. A cancelled reservation can reopen demand via `release_cancelled_allocation`. Already released allocation IDs are retained, so reopening the same commitment again or reusing its ID fails.

A route rejects duplicate delivery and reservation IDs. A plan rejects duplicate route IDs and duplicate deliveries or reservations across routes. Capacity is the sum of each manifest quantity times grams per unit and is checked against the embedded vehicle snapshot. A plan may contain zero routes. Its lifecycle describes the planning record independently of live delivery progress.

## Lifecycles

| Entity | Allowed transitions |
| --- | --- |
| Reservation | `reserved → in_transit → delivered`, or `reserved → cancelled`. |
| Delivery | `planned → in_transit → completed`, or `planned → cancelled`. |
| Volunteer | `available → assigned` or `unavailable`. `assigned → available` or `unavailable` requires the current delivery ID. `unavailable → available`. |
| Optimization plan | `draft → approved → active → completed` or `superseded` from active. Draft and approved plans may be cancelled. |

Same-state transitions and transitions out of terminal states are rejected. A completed delivery records a completion timestamp and is immutable through the domain API. A volunteer can hold one assignment on its current snapshot and must release it before accepting another.

Use `transition_delivery` to advance a delivery and its matching reservation together. It checks delivery, reservation, and inventory versions, validates that the two snapshots agree on the allocation and lifecycle state, and returns both new snapshots only on success. This is a pure operation. A future adapter will be responsible for committing the returned snapshots together.

## Inventory accounting

`Inventory.balance` derives all four buckets from cumulative receipts and the reservation ledger. Each ledger is scoped to one center and resource. A reservation requires a committed allocation from a current demand snapshot.

| Operation | Accounting |
| --- | --- |
| Receipt | Increase cumulative receipts and available stock. |
| Reserve | Move available to reserved. Reject quantities beyond available stock and duplicate reservation or allocation IDs. |
| Collect | Move reserved to in transit. |
| Complete | Move in transit to delivered. Delivered is cumulative. |
| Cancel before collection | Move reserved to available. Keep the cancelled reservation as a terminal record. |

At every accepted snapshot, `available + reserved + in_transit + delivered = received_quantity`. In-transit and delivered stock stay out of available. Cancelling an already cancelled reservation is rejected, and cancellation after collection is rejected. Returning collected cargo would require a separately defined operation. Repeated receipt commands with the same expected version are rejected. Separate receipt commands against successive versions are distinct receipts.

## Event contracts

`DOMAIN_EVENT_ADAPTER` validates the event union by `event_type`. Each wire event carries `event_id`, `event_type`, integer `schema_version` (currently 1), `aggregate_id`, positive `aggregate_version`, UTC-normalized `timestamp`, `correlation_id`, and a typed `payload`. Unknown event types, unsupported schema versions, extra fields, and mismatched payloads are rejected.

| Event type | Aggregate | Payload |
| --- | --- | --- |
| `demand.changed` | Resource demand | Shelter and resource IDs, requested and outstanding quantities. |
| `inventory.changed` | Inventory | Center and resource IDs, change kind, positive quantity, resulting balance, and reservation ID for reservation-related changes. |
| `volunteer.cancelled` | Volunteer | Delivery ID and cancellation reason. |
| `delivery.completed` | Delivery | Reservation, shelter, and resource IDs and positive delivered quantity. |
| `replanning.requested` | Optimization plan | Trigger event ID and reason. Its trigger must identify a different event. |
| `disruption.recorded` | Disruption | Kind, observation time, description, and source. External observations require a source reference. Synthetic observations carry the explicit `synthetic` source. |

The event ID identifies the event for future replay deduplication. The correlation ID groups related events. A standalone event contract validates structure and local invariants. Comparing event versions against stored state is a later responsibility.
