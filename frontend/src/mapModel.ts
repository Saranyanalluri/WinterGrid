import type { Schemas } from "./api/contract";

export type Snapshot = Schemas["OperationsMap"];
export type Urgency = Schemas["Urgency"];
export type Point = [number, number];
export type Kind = "shelter" | "warehouse" | "volunteer";
export type MapItem = {
  key: string; id: string; name: string; kind: Kind; point: Point;
  urgency?: Urgency; detail: string;
  fulfillment?: "fulfilled" | "partial" | "open";
};
export type MapRoute = {
  data: Schemas["MapRoute"];
  points: Point[];
  usesRoadGeometry?: boolean;
  stops: { stop: Schemas["RouteStop"]; point: Point; name: string; sequence: number }[];
};
export type Filters = Record<Kind | "routes", boolean> & { urgency: Urgency | "all" };

export const initialFilters: Filters = {
  shelter: true, warehouse: true, volunteer: true, routes: true, urgency: "all",
};
export const urgencyOrder: Urgency[] = ["low", "normal", "high", "critical"];

export function assignmentStatus({ commitments, disabled }: Schemas["MapRoute"]) {
  if (commitments.length && commitments.every(({ status }) => status === "delivered")) return "completed";
  if (commitments.length && commitments.every(({ status }) => status !== "reserved" && status !== "in_transit")) return "closed";
  return disabled ? "route_paused" : "planned";
}

export function pendingDeliveryQuantity(demand: Schemas["MapDemand"]) {
  return demand.requested_quantity - demand.outstanding_quantity - demand.fulfilled_quantity;
}

export function mapModel(snapshot: Snapshot) {
  const sites = new Map<string, MapItem>();
  const markers: MapItem[] = [];
  for (const item of snapshot.shelters) {
    const requests = snapshot.demands.filter((request) => request.shelter_id === item.id && request.requested_quantity > 0);
    const active = requests.filter((request) => request.outstanding_quantity > 0);
    const complete = requests.filter((request) => request.fulfilled_quantity >= request.requested_quantity).length;
    const priority = [...urgencyOrder].reverse().find((urgency) =>
      active.some((request) => request.urgency === urgency));
    const marker: MapItem = {
      key: "shelter:" + item.id, id: item.id, name: item.name, kind: "shelter",
      point: [item.latitude_deg, item.longitude_deg], urgency: priority,
      detail: requests.length ? complete + " of " + requests.length + " requests fully delivered" : "No requests",
      fulfillment: !requests.length ? undefined : complete === requests.length ? "fulfilled"
        : requests.some((row) => row.fulfilled_quantity > 0) ? "partial" : "open",
    };
    sites.set(item.id, marker);
    markers.push(marker);
  }
  for (const item of snapshot.warehouses) {
    const marker: MapItem = {
      key: "warehouse:" + item.id, id: item.id, name: item.name, kind: "warehouse",
      point: [item.latitude_deg, item.longitude_deg], detail: "Collection and pickup site",
    };
    sites.set(item.id, marker);
    markers.push(marker);
  }
  const routes = snapshot.routes.map((data) => {
    const stops = data.route.stops.flatMap((stop, index) => {
      const site = sites.get(stop.site_id);
      return site ? [{ stop, point: site.point, name: site.name, sequence: index + 1 }] : [];
    });
    const origin = stops.find((item) => item.sequence === 1);
    const volunteer = snapshot.volunteers.find((item) => item.id === data.route.volunteer_id);
    if (volunteer && origin) {
      markers.push({
        key: "volunteer:" + volunteer.id, id: volunteer.id, name: volunteer.name, kind: "volunteer",
        point: origin.point,
        detail: "Planned departure at " + origin.name + " · No GPS position",
      });
    }
    return { data, stops, points: stops.length === data.route.stops.length ? stops.map((stop) => stop.point) : [] };
  });
  return { markers, routes };
}

export function filterMap(model: ReturnType<typeof mapModel>, filters: Filters) {
  return {
    markers: model.markers.filter((item) => filters[item.kind] && (
      item.kind !== "shelter" || filters.urgency === "all" || filters.urgency === item.urgency
    )),
    routes: filters.routes ? model.routes : [],
  };
}

export function protectedStatus(status: Schemas["BatchStatus"]) {
  return status === "in_transit" || status === "delivered";
}
