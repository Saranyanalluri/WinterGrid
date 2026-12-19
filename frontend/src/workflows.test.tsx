import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { fixture } from "./operations.fixture";
import { RecoveryAlerts } from "./operationsMap";
import { disruptionPayload, OperationComparison, solverLabel, urgencyFirst } from "./workflows";

test("versions disruption events using the authoritative plan and event cursor", () => {
  const unavailable = disruptionPayload(fixture, "test-op", { type: "volunteer.unavailable", volunteer: "v1" });
  expect(unavailable).toMatchObject({ operation_id: "test-op", expected_plan_version: 2,
    event: { aggregate_id: "v1", aggregate_version: 4, timestamp: fixture.operational_time } });
  const closed = disruptionPayload(fixture, "test-road", { type: "travel.changed", origin: "w1", destination: "s1", closed: true });
  expect(closed.event).toMatchObject({ aggregate_version: 3, payload: { closed: true } });
  const urgency = disruptionPayload(fixture, "test-urgency", { type: "demand.urgency.changed", demand: "d1", urgency: "high" });
  expect(urgency.event.aggregate_version).toBe(6);
});

test("shows actual recovery, protected commitments and independent solver statuses", () => {
  const html = renderToStaticMarkup(<>
    <RecoveryAlerts incidents={[{ vehicle_id: "truck1", volunteer_id: "v1", allocation_ids: ["alloc-1"], reason: "verify_cargo_custody_and_safe_handoff" }]} />
    <OperationComparison result={{
      event_id: "event", event_type: "volunteer.unavailable", aggregate_id: "v1", mode: "incremental",
      status: "recovery_required", previous_version: 2, new_version: 3, runtime_seconds: 1,
      before: { weighted_unmet: 3, requested: 5, covered: 3, travel_metres: 2100 },
      after: { weighted_unmet: 3, requested: 5, covered: 3, travel_metres: 2100 },
      explanation: "validated_remaining_work_published_atomically",
      allocation_status: "OPTIMAL", routing_status: "FEASIBLE", preserved_commitments: ["batch-1"],
    }} />
  </>);
  expect(html).toContain("Recovery required");
  expect(html).toContain('role="alert"');
  expect(html).toContain("batch-1");
  expect(html).toContain("Optimal · solver proof");
  expect(html).toContain("Feasible · proof unavailable");
  expect(html).toContain("validated_remaining_work_published_atomically");
  expect(html).toContain("Before and after disruption");
  expect(solverLabel("UNKNOWN")).toBe("Unknown");
});

test("labels a failed initial plan as planning and shows the unchanged version", () => {
  const unchanged = { weighted_unmet: 486, requested: 178, covered: 0, travel_metres: 0 };
  const html = renderToStaticMarkup(<OperationComparison result={{
    event_id: "initial-event", event_type: "planning.requested", aggregate_id: "operations",
    mode: "incremental", status: "ignored_stale_event", previous_version: 1, new_version: 1,
    runtime_seconds: 0.1, before: unchanged, after: unchanged,
    explanation: "event_version_already_superseded",
  }} />);
  expect(html).toContain("Before and after initial planning");
  expect(html).not.toContain("Before and after disruption");
  expect(html).toContain("Plan version 1 → 1");
  expect(html).toContain("No solver result");
});

test("quick selection orders requests by urgency and respects the 50-request cap", () => {
  const rows = [
    { id: "a", urgency: "low" }, { id: "b", urgency: "critical" },
    { id: "c", urgency: "high" }, { id: "d", urgency: "critical" }, { id: "e", urgency: "normal" },
  ];
  expect(urgencyFirst(rows)).toEqual(["b", "d", "c", "e", "a"]);
  expect(urgencyFirst(rows, ["critical", "high"])).toEqual(["b", "d", "c"]);
  expect(urgencyFirst(Array.from({ length: 60 }, (_, i) => ({ id: "r" + i, urgency: "normal" })))).toHaveLength(50);
});
