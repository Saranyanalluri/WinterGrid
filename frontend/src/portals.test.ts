import { expect, test } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { custodyAction, custodyCommand, DeliveryTiming } from "./portals";
import { visiblePages } from "./navigation";
import type { Schemas } from "./api/contract";

test("a paused route blocks pickup but permits its assigned custodian to record a handoff", () => {
  expect(custodyAction("reserved", false)).toBe("collect");
  expect(custodyAction("reserved", true)).toBeNull();
  expect(custodyAction("in_transit", true)).toBe("deliver");
  expect(custodyAction("delivered", false)).toBeNull();
  expect(custodyAction("expired", false)).toBeNull();
});

test("confirms custody at a current ledger timestamp and version", () => {
  const booking: Schemas["RouteCommitment"] = {
    allocation: {
      id: "allocation-one", collection_center_id: "center-one", created_at: "2026-12-17T00:30:00Z",
      demand_id: "demand-one", quantity: 2, resource_id: "blanket", shelter_id: "shelter-one",
    },
    batch_id: "batch-one", status: "in_transit", version: 3, updated_at: "2026-12-17T01:00:00Z",
  };
  expect(custodyCommand("operation-one", "2026-12-17T00:00:00Z", booking)).toEqual({
    operation_id: "operation-one", expected_batch_version: 3, at: "2026-12-17T01:00:00.000Z",
  });
});

test("offers portal oversight only in the coordinator navigation", () => {
  expect(visiblePages("coordinator").some((item) => item.id === "oversight")).toBe(true);
  expect(visiblePages("volunteer").some((item) => item.id === "oversight")).toBe(false);
  expect(visiblePages("shelter").some((item) => item.id === "oversight")).toBe(false);
});

test("labels confirmed delivery and shelter receipt with their separate clocks", () => {
  const html = renderToStaticMarkup(createElement(DeliveryTiming, { delivery: {
    id: "assignment-1", request_id: "request-1", resource_id: "blanket", quantity: 10,
    status: "completed", version: 3, route_disabled: true,
    completed_at: "2026-12-17T00:00:00Z",
    received_quantity: 10, receipt_recorded_at: "2026-12-18T10:00:00Z",
  } }));
  expect(html).toContain("Delivery confirmed (scenario time)");
  expect(html).toContain('dateTime="2026-12-17T00:00:00Z"');
  expect(html).toContain("Shelter receipt · 10 units");
  expect(html).toContain('dateTime="2026-12-18T10:00:00Z"');
  expect(html).toContain("(server time)");
  expect(html).not.toContain("Route paused");
});
