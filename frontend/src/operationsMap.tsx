import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createLeafletMap, loadLeaflet } from "./leaflet";
import { assignmentStatus, filterMap, initialFilters, mapModel, pendingDeliveryQuantity, protectedStatus, urgencyOrder } from "./mapModel";
import type { Filters, MapItem, Snapshot } from "./mapModel";
import type { Schemas } from "./api/contract";
import type { Api } from "./api/client";
import { roadLabel } from "./providers";
import { Badge, Button, Card, DataTable, ErrorNotice, Feedback, StatusBadge, label } from "./ui";

const number = new Intl.NumberFormat("en-IN");
export const formatQuantity = (quantity: number) => number.format(quantity);

export function RecoveryAlerts({ incidents }: { incidents: Schemas["Recovery"][] }) {
  if (!incidents.length) return null;
  return <aside className="error-notice recovery-notice" role="alert">
    <div><strong>Recovery required</strong>
      <ul>{incidents.map((item) => <li key={item.vehicle_id}>
        {item.vehicle_id} · Volunteer {item.volunteer_id} · {label(item.reason)}
        <small className="commitment-ids">Protected allocations {item.allocation_ids.join(", ")}</small>
      </li>)}</ul>
    </div>
  </aside>;
}

export function RouteDetails({ entry, names, resources, historical = false }: {
  entry: Schemas["MapRoute"]; names: Map<string, string>; resources: Map<string, string>;
  historical?: boolean;
}) {
  const { route } = entry;
  const maximum = Math.max(0, ...route.stops.map((stop) => stop.load_after_grams));
  return <div className="route-details">
    <dl className="detail-grid">
      <div><dt>Vehicle</dt><dd>{route.vehicle_id}</dd></div>
      <div><dt>Assigned volunteer</dt><dd>{names.get(route.volunteer_id) ?? route.volunteer_id}</dd></div>
      <div><dt>Assignment status</dt><dd><StatusBadge status={historical ? "historical_snapshot" : assignmentStatus(entry)} /></dd></div>
      <div><dt>Estimated distance</dt><dd>{(route.distance_metres / 1000).toFixed(1)} km</dd></div>
      <div><dt>Peak planned load</dt><dd>{formatQuantity(maximum / 1000)} / {formatQuantity(route.capacity_grams / 1000)} kg</dd></div>
      <div><dt>Planned duration</dt><dd>{Math.ceil(route.duration_seconds / 60)} min</dd></div>
    </dl>
    <p className="muted">{roadLabel(entry.basis)}. Stop times are estimates on the scenario clock.
      {entry.basis?.road && " Matrix retrieved " + new Date(entry.basis.road.retrieved_at).toLocaleString() + "."}</p>
    <h3>Planned stop sequence</h3>
    <DataTable caption="Planned stop sequence" headers={["Stop", "Site", "Action", "Planned arrival", "Load after"]} rows={route.stops.map((stop, index) => ({
      id: String(index), cells: [String(index + 1), names.get(stop.site_id) ?? stop.site_id, label(stop.kind),
        new Date(stop.arrival_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST",
        formatQuantity(stop.load_after_grams / 1000) + " kg"],
    }))} />
    <h3>Published allocations and delivery status</h3>
    <DataTable caption="Published allocations" headers={["Allocation", "From", "To", "Resource", "Quantity", "Delivery state"]} rows={entry.commitments.map((item) => ({
      id: item.batch_id, cells: [
        item.allocation.id, names.get(item.allocation.collection_center_id) ?? item.allocation.collection_center_id,
        names.get(item.allocation.shelter_id) ?? item.allocation.shelter_id,
        resources.get(item.allocation.resource_id) ?? item.allocation.resource_id, formatQuantity(item.allocation.quantity),
        <div className="inline-badges"><StatusBadge status={item.status} />
          {protectedStatus(item.status) && <Badge tone="success">Protected</Badge>}</div>,
      ],
    }))} />
  </div>;
}

function SiteDetails({ item, snapshot }: { item: MapItem; snapshot: Snapshot }) {
  const resources = new Map(snapshot.resources.map((resource) => [resource.id, resource.name]));
  const demands = snapshot.demands.filter((row) => row.shelter_id === item.id);
  const stocks = snapshot.inventory.filter((row) => row.collection_center_id === item.id);
  return <div className="card-body">
    <dl className="detail-grid">
      <div><dt>Location type</dt><dd>{label(item.kind)}</dd></div>
      <div><dt>{item.kind === "volunteer" ? "Planned departure coordinates" : "Coordinates"}</dt>
        <dd>{item.point.map((value) => value.toFixed(4)).join(", ")}</dd></div>
    </dl>
    <p className="muted">{item.detail}</p>
    {item.kind === "shelter" && <DataTable caption="Shelter requests" headers={["Resource", "Urgency", "Requested", "Unallocated", "Allocated, not delivered", "Delivered", "Fulfillment"]}
      rows={demands.map((row) => ({ id: row.id, cells: [
        resources.get(row.resource_id) ?? row.resource_id, <span><Badge tone={row.urgency === "critical" ? "danger" : row.urgency === "high" ? "warning" : "neutral"}>{label(row.urgency)}</Badge>
          {row.base_urgency && row.base_urgency !== row.urgency && <small className="commitment-ids">Weather-adjusted from {label(row.base_urgency)}</small>}</span>,
        row.requested_quantity, row.outstanding_quantity, pendingDeliveryQuantity(row), row.fulfilled_quantity,
        row.requested_quantity > 0 ? <progress max={row.requested_quantity} value={row.fulfilled_quantity}
          aria-label={(resources.get(row.resource_id) ?? row.resource_id) + " delivered " + row.fulfilled_quantity + " of " + row.requested_quantity} /> : "—",
      ] }))} />}
    {item.kind === "warehouse" && <DataTable caption="Warehouse stock" headers={["Resource", "Available", "Reserved", "In transit", "Delivered"]}
      rows={stocks.map((row) => ({ id: row.resource_id, cells: [
        resources.get(row.resource_id) ?? row.resource_id, row.balance.available,
        row.balance.reserved, row.balance.in_transit, row.balance.delivered,
      ] }))} />}
  </div>;
}

function GeometryControls({ api, vehicle, version, onShape }: {
  api: Api; vehicle: string; version: number; onShape: (shape: Schemas["RoadGeometry"]) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Schemas["GeometryView"]>();
  const [error, setError] = useState<unknown>();
  const [pending, setPending] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const args = { params: { vehicle_id: vehicle }, query: { version }, signal: controller.signal };
    const endpoint = attempt ? "POST /api/v1/routes/{vehicle_id}/geometry" : "GET /api/v1/routes/{vehicle_id}/geometry";
    api.request(endpoint, args).then((value) => {
      if (controller.signal.aborted) return;
      setResult(value);
      if (value.geometry) onShape(value.geometry);
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(failure);
    }).finally(() => {
      if (!controller.signal.aborted) setPending(false);
    });
    return () => controller.abort();
  }, [api, vehicle, version, attempt, onShape]);
  return <div className="card-body">
    {error !== undefined && <ErrorNotice error={error} />}
    <p className="muted" role="status">{pending ? "Checking road shape…" : result?.geometry
      ? "OSRM display shape retrieved " + new Date(result.geometry.retrieved_at).toLocaleString() + "."
      : "Road shape " + label(result?.outcome ?? "unavailable").toLowerCase() + ". Dashed lines connect planned stops."}</p>
    {!pending && !result?.geometry && <Button onClick={() => {
      setError(undefined);
      setPending(true);
      setAttempt(attempt + 1);
    }}>Load road shape</Button>}
  </div>;
}

export function OperationsMapView({ snapshot, api, offline = false }: { snapshot: Snapshot; api: Api; offline?: boolean }) {
  const [filters, setFilters] = useState<Filters>(initialFilters);
  const [selected, setSelected] = useState("");
  const [tiles, setTiles] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [failure, setFailure] = useState<"library" | "tiles">();
  const [loaded, setLoaded] = useState(false);
  const [roadShape, setRoadShape] = useState<{ key: string; shape: Schemas["RoadGeometry"] }>();
  const host = useRef<HTMLDivElement>(null);
  const renderer = useRef<ReturnType<typeof createLeafletMap>>(null);
  const fitOnLoad = useRef(true);
  const data = useMemo(() => mapModel(snapshot), [snapshot]);
  const filtered = useMemo(() => filterMap(data, filters), [data, filters]);
  const displayed = filtered.markers.find((item) => item.key === selected);
  const selectedRoute = filtered.routes.find((item) => "route:" + item.data.route.vehicle_id === selected);
  const geometryKey = snapshot.plan && selectedRoute?.data.basis?.method === "osrm"
    && !selectedRoute.data.disabled && !offline
    ? snapshot.plan.version + ":" + selectedRoute.data.route.vehicle_id : undefined;
  const showShape = useCallback((shape: Schemas["RoadGeometry"]) => {
    if (geometryKey) setRoadShape({ key: geometryKey, shape });
  }, [geometryKey]);
  const names = new Map([...snapshot.shelters, ...snapshot.warehouses, ...snapshot.volunteers].map((item) => [item.id, item.name]));
  const resources = new Map(snapshot.resources.map((item) => [item.id, item.name]));

  useEffect(() => {
    let abandoned = false;
    setLoaded(false);
    setFailure(undefined);
    fitOnLoad.current = true;
    loadLeaflet().then((leaflet) => {
      if (abandoned || !host.current) return;
      renderer.current = createLeafletMap(leaflet, host.current, {
        onTileError: () => setFailure("tiles"), onSelect: setSelected,
      });
      setLoaded(true);
    }).catch(() => { if (!abandoned) setFailure("library"); });
    return () => {
      abandoned = true;
      renderer.current?.dispose();
      renderer.current = null;
    };
  }, [attempt]);

  useEffect(() => {
    if (!loaded) return;
    setFailure((current) => current === "tiles" ? undefined : current);
    renderer.current?.setBasemapVisible(tiles && !offline);
  }, [loaded, tiles, offline]);

  useEffect(() => {
    if (!loaded) return;
    const routes = filtered.routes.map((route) => route === selectedRoute && roadShape && geometryKey === roadShape.key
      ? { ...route, points: roadShape.shape.points, usesRoadGeometry: true } : route);
    renderer.current?.render(filtered.markers, routes, selected);
    if (fitOnLoad.current) {
      fitOnLoad.current = false;
      renderer.current?.fit(filtered.markers.map((point) => point.point));
    }
  }, [loaded, filtered, selected, selectedRoute, geometryKey, roadShape]);

  function selectItem(key: string) {
    setSelected(key);
    const item = filtered.markers.find((marker) => marker.key === key);
    if (item) renderer.current?.focus(item.point);
  }

  return <div className="workspace-stack">
    {offline && <p className="map-warning" role="status">
      Offline · Showing the last retrieved snapshot. Basemap requests are paused.
    </p>}
    <RecoveryAlerts incidents={snapshot.recovery} />
    <Card title="Delhi operations" icon="map" extra={snapshot.synthetic && <Badge>Synthetic demo</Badge>}>
      <div className="card-body map-tools">
        <fieldset className="filter-fieldset"><legend>Map layers</legend>
          {(["shelter", "warehouse", "volunteer", "routes"] as const).map((type) =>
            <label key={type}><input type="checkbox" checked={filters[type]}
              onChange={(event) => setFilters({ ...filters, [type]: event.target.checked })} />
              {type === "routes" ? "Planned routes" : label(type) + "s"}
            </label>,
          )}
        </fieldset>
        <label className="inline-select">Shelter urgency
          <select value={filters.urgency} onChange={(event) => setFilters({ ...filters, urgency: event.target.value as Filters["urgency"] })}>
            <option value="all">All levels</option>{[...urgencyOrder].reverse().map((urgency) =>
              <option key={urgency} value={urgency}>{label(urgency)}</option>)}
          </select>
        </label>
        <Button onClick={() => renderer.current?.fit(filtered.markers.map((item) => item.point))} disabled={!loaded}>Fit visible sites</Button>
        <Button onClick={() => setTiles((visible) => !visible)} disabled={!loaded || offline}>{tiles && !offline ? "Hide basemap" : "Show basemap"}</Button>
      </div>
      <div ref={host} className={"operations-map" + (failure === "library" ? " map-hidden" : "")}
        role="region" aria-label="Interactive operational map" />
      {failure && <div className="map-warning" role="status">
        <span>{failure === "library" ? "Map library unavailable. Browse the location and route details below."
          : "Basemap tiles are unavailable. Operational markers, route overlays and the directory remain available."}</span>
        {failure === "library" && <Button onClick={() => setAttempt(attempt + 1)}>Retry map</Button>}
      </div>}
      {!loaded && !failure && <p className="map-warning" role="status">Loading map…</p>}
      <div className="map-footer">
        <ul aria-label="Map legend"><li>S Shelter</li><li>W Warehouse</li><li>V Planned crew origin</li>
          <li>Amber / red shelters · high / critical</li><li>Green ring · fully delivered</li>
          <li>Dashed line · stop connections</li><li>Solid line · OSRM road shape</li><li>Red route · paused with work remaining</li></ul>
        <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">© OpenStreetMap contributors</a>
        <a href="https://www.openstreetmap.org/fixthemap" target="_blank" rel="noreferrer">Report a map issue</a>
      </div>
    </Card>
    <Card title="Locations and route details" icon="pin">
      <div className="card-body">
        <label className="inline-select">Inspect a site or route
          <select value={displayed || selectedRoute ? selected : ""} onChange={(event) => selectItem(event.target.value)}>
            <option value="">Choose a visible site or route</option>
            {filtered.markers.map((item) => <option key={item.key} value={item.key}>{label(item.kind)} · {item.name}</option>)}
            {filtered.routes.map(({ data: entry }) => <option key={entry.route.vehicle_id} value={"route:" + entry.route.vehicle_id}>Route · {entry.route.vehicle_id}</option>)}
          </select>
        </label>
      </div>
      {displayed ? <SiteDetails item={displayed} snapshot={snapshot} />
        : selectedRoute ? <>
          {geometryKey && snapshot.plan && <GeometryControls key={geometryKey} api={api}
            vehicle={selectedRoute.data.route.vehicle_id} version={snapshot.plan.version} onShape={showShape} />}
          <RouteDetails entry={selectedRoute.data} names={names} resources={resources} />
        </>
          : <Feedback title={filtered.markers.length || filtered.routes.length ? "Select a location or delivery route" : "No results for these filters"}>
            Volunteer markers indicate planned depot departure. GPS positions are unavailable.
          </Feedback>}
    </Card>
  </div>;
}
