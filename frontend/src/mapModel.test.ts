import { afterEach, expect, test, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createClient } from "./api/client";
import { createLeafletMap } from "./leaflet";
import { assignmentStatus, filterMap, initialFilters, mapModel, pendingDeliveryQuantity, protectedStatus } from "./mapModel";
import type { Schemas } from "./api/contract";
import { fixture } from "./operations.fixture";
import { OperationsMapView, RouteDetails } from "./operationsMap";

afterEach(() => vi.unstubAllGlobals());

test("filters shelters by outstanding urgency and distinguishes completed requests", () => {
  const model = mapModel(fixture);
  expect(model.markers.find((item) => item.id === "s1")).toMatchObject({ urgency: "critical", fulfillment: "partial" });
  expect(model.markers.find((item) => item.id === "s2")).toMatchObject({ fulfillment: "fulfilled" });
  const filtered = filterMap(model, { ...initialFilters, urgency: "critical", routes: false });
  expect(filtered.markers.map((item) => item.id)).toEqual(["s1", "w1", "v1"]);
  expect(filtered.routes).toEqual([]);
});

test("uses published stop order, marks protected stock and never places unassigned crews", () => {
  const model = mapModel(fixture);
  expect(model.routes[0].points).toEqual([[28.60, 77.20], [28.61, 77.21]]);
  expect(model.routes[0].stops.map((item) => item.sequence)).toEqual([1, 2]);
  expect(model.markers.find((item) => item.id === "v1")).toMatchObject({
    point: [28.60, 77.20], detail: expect.stringContaining("No GPS position"),
  });
  expect(model.markers.some((item) => item.id === "v2")).toBe(false);
  expect(["in_transit", "delivered", "reserved"].map((status) =>
    protectedStatus(status as "in_transit" | "delivered" | "reserved"))).toEqual([true, true, false]);
});

test("keeps the keyboard location and route inspector and OSM credit available offline", () => {
  const html = renderToStaticMarkup(createElement(OperationsMapView, {
    snapshot: fixture, api: createClient(), offline: true,
  }));
  expect(html).toContain("Inspect a site or route<select>");
  expect(html).toContain('value="route:truck1"');
  expect(html).toContain('value="shelter:s1"');
  expect(html).toContain('href="https://www.openstreetmap.org/copyright"');
});

test("separates allocations awaiting delivery from unallocated demand", () => {
  expect(pendingDeliveryQuantity(fixture.demands[0])).toBe(2);
  expect(pendingDeliveryQuantity(fixture.demands[1])).toBe(0);
});

test("shows delivered assignments as complete after a route pause", () => {
  const booking: Schemas["RouteCommitment"] = {
    batch_id: "batch-1", status: "delivered", version: 3, updated_at: fixture.operational_time,
    allocation: { id: "allocation-1", demand_id: "d1", resource_id: "blanket",
      collection_center_id: "w1", shelter_id: "s1", quantity: 1, created_at: fixture.operational_time },
  };
  const entry = { ...fixture.routes[0], commitments: [booking] };
  expect(assignmentStatus(entry)).toBe("completed");
  expect(assignmentStatus({ ...entry, commitments: [booking, { ...booking, status: "in_transit" }] })).toBe("route_paused");
  expect(assignmentStatus({ ...entry, commitments: [{ ...booking, status: "cancelled" }] })).toBe("closed");
  const html = renderToStaticMarkup(createElement(RouteDetails, { entry, names: new Map(), resources: new Map() }));
  expect(html).toContain("Completed");
  expect(html).not.toContain("Route paused");
});

test("toggles only tiles while preserving Leaflet overlays, controls and selection", () => {
  vi.stubGlobal("document", { createElement: () => ({ textContent: "" }) });
  const listeners: Record<string, () => void> = {};
  function layer(key: string) {
    return {
      addTo: vi.fn().mockReturnThis(), remove: vi.fn().mockReturnThis(), bindTooltip: vi.fn().mockReturnThis(),
      on: vi.fn().mockImplementation(function(this: unknown, event: string, callback: () => void) {
        listeners[key + ":" + event] = callback;
        return this;
      }),
    };
  }
  const map = { fitBounds: vi.fn(), panTo: vi.fn(), remove: vi.fn(), setView: vi.fn().mockReturnThis() };
  const group = { ...layer("group"), clearLayers: vi.fn() };
  const leaflet = {
    map: vi.fn(() => map), layerGroup: vi.fn(() => group), tileLayer: vi.fn(() => layer("tiles")),
    marker: vi.fn((_point, options: { title: string }) => layer(options.title)),
    polyline: vi.fn(() => layer("route")), divIcon: vi.fn(),
  };
  const onSelect = vi.fn();
  const onTileError = vi.fn();
  const presenter = createLeafletMap(leaflet, {} as HTMLDivElement, { onSelect, onTileError });
  expect(leaflet.map).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ preferCanvas: true }));
  expect(leaflet.tileLayer).not.toHaveBeenCalled();
  presenter.setBasemapVisible(true);
  const tiles = leaflet.tileLayer.mock.results[0].value;
  const model = mapModel(fixture);
  presenter.render(model.markers, model.routes, "route:truck1");
  presenter.setBasemapVisible(true);
  expect(leaflet.tileLayer).toHaveBeenCalledOnce();
  listeners["tiles:tileerror"]();
  presenter.setBasemapVisible(false);
  listeners["tiles:tileerror"]();
  expect(tiles.remove).toHaveBeenCalledOnce();
  expect(map.remove).not.toHaveBeenCalled();
  expect(leaflet.layerGroup).toHaveBeenCalledOnce();
  expect(group.clearLayers).toHaveBeenCalledOnce();
  listeners["Synthetic shelter:click"]();
  listeners["route:click"]();
  presenter.fit(model.routes[0].points);
  presenter.focus(model.routes[0].points[0]);
  presenter.setBasemapVisible(true);
  expect(leaflet.tileLayer).toHaveBeenCalledTimes(2);
  expect(leaflet.map).toHaveBeenCalledOnce();
  presenter.dispose();
  expect(onSelect.mock.calls).toEqual([["shelter:s1"], ["route:truck1"]]);
  expect(onTileError).toHaveBeenCalledOnce();
  expect(leaflet.polyline).toHaveBeenCalledWith(model.routes[0].points, expect.objectContaining({ color: "#d35466" }));
  expect(leaflet.marker).toHaveBeenCalledTimes(model.markers.length + 2);
  expect(leaflet.marker).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({
    title: "Synthetic shelter", keyboard: true,
  }));
  expect(map.fitBounds).toHaveBeenCalled();
  expect(map.panTo).toHaveBeenCalledWith([28.60, 77.20]);
  expect(map.remove).toHaveBeenCalledOnce();
});
