import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { operationPending, pollOperation } from "./api/client";
import type { Api, Operation } from "./api/client";
import type { Schemas } from "./api/contract";
import { useResource } from "./hooks";
import { pageUrl } from "./navigation";
import type { PageId, Role } from "./navigation";
import { Badge, Button, Card, DataTable, ErrorNotice, Feedback, Icon, StatusBadge, label } from "./ui";
import { OperationsMapView, RecoveryAlerts, RouteDetails } from "./operationsMap";
import { ProviderPanel } from "./providers";
import { BenchmarkComparison } from "./benchmarks";
import { DisruptionWorkflow, OperationComparison, PlanWorkflow, useOperations } from "./workflows";
import type { Snapshot } from "./mapModel";
import { PortalOversight, ShelterPortal, VolunteerPortal } from "./portals";

export interface PageContext {
  api: Api;
  authenticated: boolean;
  online: boolean;
  refresh: number;
  role?: Role;
  operationId: string;
  retry: () => void;
  signIn: () => void;
}

const num = new Intl.NumberFormat("en-IN");
const utc = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
});

function count(value?: number) {
  return value === undefined ? "—" : num.format(value);
}

function timestamp(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? "—" : String(utc.format(date)) + " IST";
}

const buckets = ["available", "reserved", "in_transit", "delivered"] as const;

function Access({ context, loading, error }: { context: PageContext; loading?: boolean; error?: unknown }) {
  if (!context.online) return <Feedback title="You are offline" icon="activity">Reconnect to retrieve current operational data.</Feedback>;
  if (!context.authenticated) return <Feedback title="Sign in to access this workspace" icon="shield">
    <Button onClick={context.signIn}>Sign in</Button>
  </Feedback>;
  if (error) return <ErrorNotice error={error} retry={context.retry} signIn={context.signIn} />;
  if (loading) return <Feedback title="Loading records…" icon="pulse" busy />;
  return null;
}

const overview = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/dashboard", { signal });
const analytics = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/metrics", { signal });
const benchmarkReport = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/benchmarks", { signal });

function StockFlow({ stock }: { stock?: Schemas["InventoryBalance"] }) {
  const total = stock ? buckets.reduce((sum, key) => sum + stock[key], 0) : 0;
  return <>
    <div className="stock-track" aria-hidden="true">
      {total > 0 && buckets.map((key) => <span key={key} className={key}
        style={{ width: (stock![key] / total * 100) + "%" }} />)}
    </div>
    <dl className="stock-legend">{buckets.map((key) => <div key={key}>
      <dt><span className={"legend-dot " + key} />{label(key)}</dt><dd>{count(stock?.[key])}</dd>
    </div>)}</dl>
  </>;
}

function Metric({ title, value, icon, detail }: { title: string; value?: number; icon: string; detail: string }) {
  return <section className="metric card">
    <div className="metric-label">{title}<span className="metric-icon"><Icon name={icon} size={19} /></span></div>
    <strong>{count(value)}</strong><span className="muted">{detail}</span>
  </section>;
}

function OperationForm({ page, current = "" }: { page: PageId; current?: string }) {
  const [id, setId] = useState(current);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    window.location.hash = pageUrl(page, id.trim());
  }

  return <form className="operation-form" onSubmit={submit}>
    <label htmlFor="operation-key">Operation ID</label>
    <div className="input-action">
      <input id="operation-key" value={id} onChange={(event) => setId(event.target.value)}
        placeholder="e.g. plan-42" pattern="[a-z0-9][a-z0-9_\-]{0,63}" required maxLength={64}
        title="Use lowercase letters, numbers, underscores or hyphens." autoComplete="off" />
      <Button type="submit" variant="primary">Track<Icon name="arrow" size={16} /></Button>
    </div>
  </form>;
}

const operationPattern = /^[a-z0-9][a-z0-9_-]{0,63}$/;

function OperationTracker({ context, page, local = false }: { context: PageContext; page: PageId; local?: boolean }) {
  const { api, online, authenticated, operationId } = context;
  const [result, setResult] = useState<Operation>();
  const [error, setError] = useState<unknown>();
  const [launchError, setLaunchError] = useState<unknown>();
  const [launching, setLaunching] = useState(false);
  const completed = useRef(new Set<string>());
  const valid = operationPattern.test(operationId);
  useEffect(() => {
    setResult(undefined);
    setError(undefined);
    if (!authenticated || !online || !valid) return;
    return pollOperation(api, operationId, {
      onUpdate: (value) => {
        setError(undefined);
        setResult(value);
        if (!operationPending(value.status) && !completed.current.has(value.operation_id)) {
          completed.current.add(value.operation_id);
          context.retry();
        }
      },
      onError: (issue) => { setResult(undefined); setError(issue); },
    });
  }, [api, online, authenticated, operationId, valid, context.refresh]);

  async function runLocal() {
    setLaunching(true);
    setLaunchError(undefined);
    try {
      await api.request("POST /api/v1/operations/{operation_id}/run", { params: { operation_id: operationId } });
      context.retry();
    } catch (issue) {
      setLaunchError(issue);
    } finally {
      setLaunching(false);
    }
  }

  return <Card title="Operation tracker" icon="pulse" extra={result && <StatusBadge status={result.status} />}>
    <div className="card-body tracker-body">
      <p className="muted">Follow an existing planning or disruption operation using the ID returned by the API.</p>
      <OperationForm key={operationId} page={page} current={operationId} />
      {operationId && (!valid
        ? <p role="alert" className="muted">Enter a valid operation ID.</p>
        : <Access context={context} error={error} loading={!result && !error} />)}
      {result && online && authenticated && <div className="operation-result" role="status">
        <strong>{result.operation_id}</strong>
        {result.error_code && <p>{label(result.error_code)}</p>}
        {result.result && <>
          <RecoveryAlerts incidents={result.result.recovery ?? []} />
          <OperationComparison result={result.result} />
        </>}
        {local && operationPending(result.status) && <Button disabled={launching} onClick={runLocal}>
          {launching ? "Executing…" : "Run or resume locally"}
        </Button>}
      </div>}
      {launchError !== undefined && <ErrorNotice error={launchError} signIn={context.signIn} />}
    </div>
  </Card>;
}

export function walkthrough(version: number) {
  return [
    { id: "plan", page: "plans", done: version > 1, available: true,
      title: "Generate the first delivery plan",
      detail: "Select requests by urgency. CP-SAT allocates stock and RoutingModel builds validated routes." },
    { id: "map", page: "map", done: false, available: version > 1,
      title: "Inspect routes on the Operations Map",
      detail: "Follow each crew from collection center to shelter, with reservations and stop order." },
    { id: "disrupt", page: "disruptions", done: version > 2, available: version > 1,
      title: "Simulate a disruption",
      detail: "Withdraw a volunteer or close a road. Incremental replanning protects collected cargo." },
    { id: "audit", page: "audit", done: false, available: version > 1,
      title: "Trace every unit in Audit History",
      detail: "Each reservation, collection and delivery is recorded and the inventory ledger reconciles." },
  ] as const;
}

function Walkthrough({ version }: { version: number }) {
  const steps = walkthrough(version);
  const next = steps.find((step) => step.available && !step.done);
  return <Card title="Demo walkthrough" icon="arrow">
    <ol className="walkthrough">
      {steps.map((step, index) => <li key={step.id} className={step.done ? "done" : step === next ? "next" : undefined}>
        <span className="step-number" aria-hidden="true">{step.done ? "✓" : index + 1}</span>
        <span><strong>{step.available ? <a className="text-link" href={pageUrl(step.page)}>{step.title}</a> : step.title}</strong>
          <small>{step.detail}</small>
          {step.done && <span className="visually-hidden"> (completed)</span>}
          {step === next && <Badge tone="success">Next</Badge>}
        </span>
      </li>)}
    </ol>
  </Card>;
}

export function CommandCenter({ context }: { context: PageContext }) {
  const { api, authenticated, online, refresh } = context;
  const { data, error } = useResource(api, overview, authenticated && online, refresh);
  const operational = useOperations(context);
  const showNotice = !online || !authenticated || error !== undefined || !data;
  const stock = online && authenticated ? data?.metrics.stock : undefined;
  return <>
    {operational.data && online && <RecoveryAlerts incidents={operational.data.recovery} />}
    {showNotice && <div className="notice-slot">
      {online && !authenticated
        ? <div className="session-notice">
          <span className="notice-icon"><Icon name="shield" /></span>
          <div><strong>Operational data requires sign-in</strong><p>Connect an authorized session to view inventory, shelters, crews and delivery plans.</p></div>
          <Button variant="primary" onClick={context.signIn}>Connect session<Icon name="arrow" size={16} /></Button>
        </div>
        : <Access context={context} error={error} loading={!data && !error} />}
    </div>}
    {online && authenticated && data && <Walkthrough version={data.plan.version} />}
    <div className="metrics-grid">
      <Metric title="Shelters" icon="home" value={online ? data?.shelters : undefined} detail="Registered relief locations" />
      <Metric title="Volunteers" icon="people" value={online ? data?.volunteers : undefined} detail="Registered relief crew" />
      <Metric title="Available stock" icon="box" value={stock?.available} detail="Units across resource types" />
      <Metric title="Planned routes" icon="truck" value={online ? data?.plan.route_count : undefined} detail="Routes in the current plan" />
    </div>
    <div className="dashboard-grid">
      <Card title="Delivery overview" icon="truck"
        extra={data?.plan.status && online && <StatusBadge status={data.plan.status} />}>
        <div className="card-body overview-body">
          <div className="overview-icon"><Icon name="truck" size={30} /></div>
          <div><strong>{online && data ? "Plan version " + data.plan.version : "Current delivery plan"}</strong>
            <p className="muted">{online && data
              ? count(data.plan.route_count) + " planned routes · " + count(data.plan.disabled_vehicles?.length ?? 0) + " disabled vehicles"
              : "Review assigned routes, plan revisions and vehicles that need attention."}</p>
          </div>
        </div>
        <div className="card-footer"><a className="text-link" href={pageUrl("plans")}>View delivery plans <Icon name="arrow" size={16} /></a></div>
      </Card>
      <Card title="Operation tracker" icon="pulse">
        <div className="card-body tracker-body">
          <p className="muted">Check the status of a submitted delivery plan or disruption response.</p>
          <OperationForm page="plans" />
        </div>
      </Card>
      <Card title="Resource flow" icon="box"
        extra={data?.synthetic && <Badge>Synthetic demo</Badge>}>
        <div className="card-body"><StockFlow stock={stock} /></div>
        <div className="card-footer"><a className="text-link" href={pageUrl("inventory")}>View inventory <Icon name="arrow" size={16} /></a></div>
      </Card>
      <Card title="Response tools" icon="activity">
        <div className="quick-links">
          <a href={pageUrl("disruptions")}><span className="quick-icon amber"><Icon name="activity" size={18} /></span>
            <span><strong>Disruption Center</strong><small>Review events and replanning outcomes</small></span><Icon name="chevron" size={17} /></a>
          <a href={pageUrl("map")}><span className="quick-icon"><Icon name="map" size={18} /></span>
            <span><strong>Operations Map</strong><small>View the location and routing foundation</small></span><Icon name="chevron" size={17} /></a>
        </div>
      </Card>
    </div>
    {operational.data && online && <div className="workspace-stack demand-summary">
      <ProviderPanel snapshot={operational.data} api={api} />
      <Card title="Demand coverage" icon="home">
        <div className="card-body"><dl className="detail-grid">
          <div><dt>Critical requests with unallocated units</dt><dd>{operational.data.demands.filter((item) => item.urgency === "critical" && item.outstanding_quantity > 0).length}</dd></div>
          <div><dt>Requests fully delivered</dt><dd>{operational.data.demands.filter((item) => item.requested_quantity > 0 && item.fulfilled_quantity >= item.requested_quantity).length} / {operational.data.demands.filter((item) => item.requested_quantity > 0).length}</dd></div>
        </dl></div>
      </Card>
      <InventoryBreakdown snapshot={operational.data} />
    </div>}
  </>;
}

function InventoryBreakdown({ snapshot }: { snapshot: Snapshot }) {
  return <Card title="Inventory by resource" icon="box">
    <DataTable caption="Inventory by resource" headers={["Resource", "Unit", "Available", "Reserved", "In transit", "Delivered"]}
      rows={snapshot.resources.map((resource) => {
        const stock = snapshot.inventory.filter((row) => row.resource_id === resource.id);
        return { id: resource.id, cells: [resource.name, resource.unit,
          ...buckets.map((key) => count(stock.reduce((total, item) => total + item.balance[key], 0))),
        ] };
      })} />
  </Card>;
}

const pageSize = 20;
type ListResult<T> = { items: T[]; next_offset: number | null };
type ListLoader<T> = (api: Api, offset: number, signal: AbortSignal) => Promise<ListResult<T>>;

function ListCard<T>({ context, title, icon, headers, load, row }: {
  context: PageContext; title: string; icon: string; headers: string[];
  load: ListLoader<T>; row: (item: T) => { id: string; cells: ReactNode[] };
}) {
  const [offset, setOffset] = useState(0);
  const fetchPage = useCallback((api: Api, signal: AbortSignal) => load(api, offset, signal), [load, offset]);
  const { data, error } = useResource(context.api, fetchPage, context.authenticated && context.online, context.refresh);
  return <Card title={title} icon={icon}>
    <Access context={context} error={error} loading={!data && !error} />
    {data && context.online && context.authenticated && <>
      <DataTable caption={title} headers={headers} rows={data.items.map(row)} />
      {(offset > 0 || data.next_offset !== null) && <div className="card-footer pagination">
        <Button onClick={() => setOffset(Math.max(0, offset - pageSize))} disabled={offset === 0}>Previous</Button>
        <span>Page {Math.floor(offset / pageSize) + 1}</span>
        <Button onClick={() => { if (data.next_offset !== null) setOffset(data.next_offset); }}
          disabled={data.next_offset === null}>Next</Button>
      </div>}
    </>}
  </Card>;
}

const query = (offset: number) => ({ offset, limit: pageSize });
const inventories: ListLoader<Schemas["Stock"]> = (api, offset, signal) =>
  api.request("GET /api/v1/inventory", { query: query(offset), signal });
const shelters: ListLoader<Schemas["Shelter"]> = (api, offset, signal) =>
  api.request("GET /api/v1/shelters", { query: query(offset), signal });
const volunteers: ListLoader<Schemas["Volunteer"]> = (api, offset, signal) =>
  api.request("GET /api/v1/volunteers", { query: query(offset), signal });
const plans: ListLoader<Schemas["PlanView"]> = (api, offset, signal) =>
  api.request("GET /api/v1/plans", { query: query(offset), signal });
const routes: ListLoader<Schemas["RouteView"]> = (api, offset, signal) =>
  api.request("GET /api/v1/routes", { query: query(offset), signal });
const events: ListLoader<Schemas["ProcessedEvent"]> = (api, offset, signal) =>
  api.request("GET /api/v1/events", { query: query(offset), signal });
const audit: ListLoader<Schemas["AuditEntry"]> = (api, offset, signal) =>
  api.request("GET /api/v1/audit", { query: query(offset), signal });

function ShelterList({ context }: { context: PageContext }) {
  return <ListCard context={context} title="Shelter directory" icon="home" load={shelters}
    headers={["Shelter", "ID", "Latitude", "Longitude"]}
    row={(item) => ({ id: item.id, cells: [item.name, item.id, item.latitude_deg.toFixed(4), item.longitude_deg.toFixed(4)] })} />;
}

function RouteList({ context }: { context: PageContext }) {
  return <ListCard context={context} title="Current routes" icon="truck" load={routes}
    headers={["Vehicle", "Volunteer", "Distance", "Stops", "Status"]}
    row={(item) => ({ id: item.route.vehicle_id, cells: [item.route.vehicle_id, item.route.volunteer_id,
      (item.route.distance_metres / 1000).toFixed(1) + " km", item.route.stops.length,
      <StatusBadge status={item.disabled ? "unavailable" : "planned"} />] })} />;
}

function Analytics({ context }: { context: PageContext }) {
  const enabled = context.authenticated && context.online;
  const { data, error } = useResource(context.api, analytics, enabled, context.refresh);
  const benchmark = useResource(context.api, benchmarkReport, enabled, context.refresh);
  return <div className="workspace-stack">
    <Card title="Benchmark comparisons" icon="chart">
      <Access context={context} error={benchmark.error} loading={benchmark.data === undefined && !benchmark.error} />
      {enabled && benchmark.data && <BenchmarkComparison report={benchmark.data} />}
      {enabled && benchmark.data === null && <Feedback title="No benchmark report is available" />}
    </Card>
    <Card title="Inventory reconciliation" icon="chart">
    <Access context={context} error={error} loading={!data && !error} />
    {data && context.online && context.authenticated && <div className="card-body">
      <p><Badge tone={data.inventory_conserved ? "success" : "danger"}>
        {data.inventory_conserved ? "Inventory reconciled" : "Inventory discrepancy"}
      </Badge></p>
      <p className="muted">{count(data.received_quantity)} units received across resource types.</p>
      <StockFlow stock={data.stock} />
    </div>}
    </Card>
  </div>;
}


function PlanningWorkspace({ context, kind }: { context: PageContext; kind: "plans" | "disruptions" }) {
  const { data, error } = useOperations(context);
  const [vehicle, setVehicle] = useState("");
  const snapshot = context.online ? data : undefined;
  const chosen = snapshot?.routes.find((item) => item.route.vehicle_id === vehicle) ?? snapshot?.routes[0];
  const names = new Map(snapshot ? [...snapshot.shelters, ...snapshot.warehouses, ...snapshot.volunteers]
    .map((item) => [item.id, item.name]) : []);
  const resources = new Map(snapshot?.resources.map((item) => [item.id, item.name]));
  return <div className="workspace-stack">
    {snapshot ? <RecoveryAlerts incidents={snapshot.recovery} />
      : <Access context={context} error={error} loading={!data && !error} />}
    {context.operationId && <OperationTracker key={context.operationId} context={context} page={kind} local={snapshot?.execution === "local"} />}
    {kind === "plans" ? <>
      {snapshot && <PlanWorkflow snapshot={snapshot} context={context} />}
      <RouteList context={context} />
      {snapshot && chosen && <Card title="Route manifest" icon="truck">
        <div className="card-body"><label className="inline-select">Inspect vehicle
          <select value={chosen.route.vehicle_id} onChange={(event) => setVehicle(event.target.value)}>
            {snapshot.routes.map((item) => <option key={item.route.vehicle_id} value={item.route.vehicle_id}>{item.route.vehicle_id}</option>)}
          </select>
        </label></div>
        <RouteDetails entry={chosen} names={names} resources={resources} />
      </Card>}
      <ListCard context={context} title="Plan history" icon="history" load={plans}
        headers={["Version", "Routes", "Status"]}
        row={(item) => ({ id: String(item.version), cells: [item.version, item.route_count,
          item.status ? <StatusBadge status={item.status} /> : "—"] })} />
    </> : <>
      {snapshot && <DisruptionWorkflow snapshot={snapshot} context={context} />}
      <ListCard context={context} title="Disruption events" icon="activity" load={events}
        headers={["Event", "Time", "Entity", "Outcome"]}
        row={(item) => ({ id: item.event.event_id, cells: [label(item.result.event_type.replaceAll(".", " ")),
          timestamp(item.event.timestamp), item.event.aggregate_id, <StatusBadge status={item.result.status} />] })} />
    </>}
    {!context.operationId && <OperationTracker context={context} page={kind} local={snapshot?.execution === "local"} />}
  </div>;
}

function GeographicWorkspace({ context }: { context: PageContext }) {
  const { data, error } = useOperations(context);
  const [lastSnapshot, setLastSnapshot] = useState<Snapshot>();
  useEffect(() => { if (data) setLastSnapshot(data); }, [data]);
  if (context.role === "coordinator") {
    if (!context.online && lastSnapshot) return <OperationsMapView snapshot={lastSnapshot} api={context.api} offline />;
    return data && context.online
      ? <OperationsMapView snapshot={data} api={context.api} />
      : <Access context={context} error={error} loading={!data && !error} />;
  }
  return <div className="workspace-stack">
    <Access context={context} />
    {context.authenticated && context.role === "shelter" && <ShelterList context={context} />}
    {context.authenticated && context.role === "volunteer" && <RouteList context={context} />}
  </div>;
}

function AuditTimeline({ context }: { context: PageContext }) {
  const [offset, setOffset] = useState(0);
  const load = useCallback((api: Api, signal: AbortSignal) => audit(api, offset, signal), [offset]);
  const { data, error } = useResource(context.api, load, context.authenticated && context.online, context.refresh);
  return <Card title="Inventory audit timeline" icon="history">
    <Access context={context} error={error} loading={!data && !error} />
    {data && context.online && <>
      <p className="card-body muted">Inventory event times use the scenario clock.</p>
      {data.items.length ? <ol className="audit-timeline">
        {data.items.map((item) =>
          <li key={item.inventory_id + ":" + item.operation_id}>
            <time dateTime={item.recorded_at}>{timestamp(item.recorded_at)}</time>
            <strong>{label(item.kind)} · {item.resource_id}</strong>
            <p>{item.collection_center_id} · {item.operation_id} · Ledger {item.previous_version} → {item.version}</p>
            <span className="muted">Available {item.before.available} → {item.after.available} · In transit {item.before.in_transit} → {item.after.in_transit}</span>
          </li>)}
      </ol> : <Feedback title="No audit changes returned" />}
      {(offset > 0 || data.next_offset !== null) && <div className="card-footer pagination">
        <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - pageSize))}>Previous</Button>
        <span>Page {Math.floor(offset / pageSize) + 1}</span>
        <Button disabled={data.next_offset === null} onClick={() => { if (data.next_offset !== null) setOffset(data.next_offset); }}>Next</Button>
      </div>}
    </>}
  </Card>;
}

export function Workspace({ id, context }: { id: PageId; context: PageContext }) {
  switch (id) {
    case "command": return <CommandCenter context={context} />;
    case "map": return <GeographicWorkspace context={context} />;
    case "inventory": return <ListCard context={context} title="Stock by collection centre" icon="box" load={inventories}
      headers={["Resource", "Collection centre", "Available", "Reserved", "In transit", "Delivered"]}
      row={(item) => ({ id: item.collection_center_id + ":" + item.resource_id,
        cells: [item.resource_id, item.collection_center_id, ...buckets.map((key) => count(item.balance[key]))] })} />;
    case "shelters": return context.role === "shelter" ? <ShelterPortal context={context} />
      : <ShelterList context={context} />;
    case "volunteers": return context.role === "volunteer" ? <VolunteerPortal context={context} />
      : <ListCard context={context} title="Volunteer directory" icon="people" load={volunteers}
      headers={["Volunteer", "ID", "Availability", "Delivery"]}
      row={(item) => ({ id: item.id, cells: [item.name, item.id,
        item.availability ? <StatusBadge status={item.availability} /> : "—", item.active_delivery_id ?? "—"] })} />;
    case "plans": return context.role === "volunteer" ? <VolunteerPortal context={context} />
      : <PlanningWorkspace kind="plans" context={context} />;
    case "disruptions": return <PlanningWorkspace kind="disruptions" context={context} />;
    case "audit": return <AuditTimeline context={context} />;
    case "analytics": return <Analytics context={context} />;
    case "oversight": return <PortalOversight context={context} />;
  }
}
