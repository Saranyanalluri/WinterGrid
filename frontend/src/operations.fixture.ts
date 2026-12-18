import type { Snapshot } from "./mapModel";

const when = "2026-12-17T00:00:00Z";

export const fixture: Snapshot = {
  synthetic: true, operational_time: when, execution: "local", distance_basis: "planning_matrix_estimate",
  plan: { version: 2, route_count: 1, status: "active" },
  shelters: [
    { id: "s1", name: "Synthetic shelter", latitude_deg: 28.61, longitude_deg: 77.21, created_at: when, updated_at: when },
    { id: "s2", name: "Synthetic shelter two", latitude_deg: 28.62, longitude_deg: 77.23, created_at: when, updated_at: when },
  ],
  warehouses: [{ id: "w1", name: "Synthetic warehouse", latitude_deg: 28.60, longitude_deg: 77.20, created_at: when, updated_at: when }],
  volunteers: [
    { id: "v1", name: "Crew one", created_at: when, updated_at: when },
    { id: "v2", name: "Unassigned crew", created_at: when, updated_at: when },
  ],
  resources: [], inventory: [],
  demands: [
    { id: "d1", shelter_id: "s1", resource_id: "blanket", version: 2, urgency: "critical",
      requested_quantity: 5, fulfilled_quantity: 1, outstanding_quantity: 2 },
    { id: "d2", shelter_id: "s2", resource_id: "blanket", version: 1, urgency: "normal",
      requested_quantity: 1, fulfilled_quantity: 1, outstanding_quantity: 0 },
  ],
  routes: [{ batch_ids: [], disabled: true, commitments: [], route: {
    vehicle_id: "truck1", volunteer_id: "v1", capacity_grams: 35000, distance_metres: 2100, duration_seconds: 600,
    stops: [
      { site_id: "w1", kind: "start", load_after_grams: 0 },
      { site_id: "s1", kind: "delivery", load_after_grams: 0 },
    ].map((stop) => ({ ...stop, kind: stop.kind as "start" | "delivery",
      arrival_at: when, departure_at: when, service_start_at: when })),
  } }],
  recovery: [],
  event_versions: { "volunteer/v1": 3, "travel/w1/s1": 2, "demand.urgency.changed/d1": 5 },
};
