import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { operationPending, pollStatus } from "./api/client";
import type { Api } from "./api/client";
import type { Schemas } from "./api/contract";
import { useResource } from "./hooks";
import { assignmentStatus, pendingDeliveryQuantity } from "./mapModel";
import { pageUrl } from "./navigation";
import { RecoveryAlerts, RouteDetails } from "./operationsMap";
import type { PageContext } from "./pages";
import { Badge, Button, Card, DataTable, ErrorNotice, Feedback, Modal, StatusBadge, label } from "./ui";

type Action = { title: string; details: string; submit: () => Promise<unknown> };
type SetAction = (action: Action) => void;
type PortalActionResult = { operation_id: string; status: Schemas["JobStatus"]; error_code?: string | null };

const loadShelter = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/portal/shelter", { signal });
const loadOversight = (api: Api, signal: AbortSignal) => api.request("GET /api/v1/portal/oversight", { signal });
const when = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" });

export function custodyAction(status: Schemas["BatchStatus"], disabled: boolean) {
  if (status === "reserved" && !disabled) return "collect";
  if (status === "in_transit") return "deliver";
  return null;
}

export function custodyCommand(
  operationId: string, operationalTime: string, item: Schemas["RouteCommitment"],
): Schemas["TransitionRequest"] {
  return {
    operation_id: operationId, expected_batch_version: item.version,
    at: new Date(Math.max(Date.parse(operationalTime), Date.parse(item.updated_at))).toISOString(),
  };
}

function date(value?: string | null) {
  return value ? when.format(new Date(value)) + " IST" : "—";
}

export function DeliveryTiming({ delivery }: { delivery: Schemas["DeliveryRecord"] }) {
  const { status, completed_at, expected_at, route_disabled, received_quantity, receipt_recorded_at } = delivery;
  return <>
    <p className="muted">{status === "completed" ? <>
      Delivery confirmed (scenario time) · {completed_at ? <time dateTime={completed_at}>{date(completed_at)}</time> : "—"}
    </> : status === "cancelled" ? "Delivery cancelled"
      : route_disabled ? "Route paused · check with the coordinator"
        : <>Planned arrival (scenario time) · {expected_at ? <time dateTime={expected_at}>{date(expected_at)}</time> : "—"}</>}</p>
    {received_quantity != null && <p>
      Shelter receipt · {received_quantity} units
      {receipt_recorded_at && <> · Recorded at <time dateTime={receipt_recorded_at}>{date(receipt_recorded_at)}</time> (server time)</>}
    </p>}
  </>;
}

function dataFrom(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  return new FormData(event.currentTarget);
}

function PortalState({ context, error }: { context: PageContext; error?: unknown }) {
  if (!context.online) return <Feedback title="You are offline" icon="activity">Reconnect to view current assignments or send an update.</Feedback>;
  if (!context.authenticated) return <Feedback title="Sign in to open your portal" icon="shield"><Button onClick={context.signIn}>Sign in</Button></Feedback>;
  if (error !== undefined) return <ErrorNotice error={error} retry={context.retry} signIn={context.signIn} />;
  return <Feedback title="Loading portal records…" icon="pulse" busy />;
}

function ActionDialog({ action, context, dismiss, onSaved }: {
  action: Action; context: PageContext; dismiss: () => void; onSaved: () => void;
}) {
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  async function confirm() {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(undefined);
    try {
      await action.submit();
      onSaved();
    } catch (issue) {
      setError(issue);
      setBusy(false);
      lock.current = false;
    }
  }
  return <Modal title={action.title} onDismiss={() => { if (!lock.current) dismiss(); }}>
    <p className="muted">{action.details}</p>
    {error !== undefined && <ErrorNotice error={error} signIn={context.signIn} />}
    <div className="dialog-actions">
      <Button disabled={busy} onClick={dismiss}>Cancel</Button>
      <Button type="button" variant="primary" disabled={busy || !context.online} onClick={confirm}>
        {busy ? "Submitting…" : "Confirm"}
      </Button>
    </div>
  </Modal>;
}

function usePortalActions(context: PageContext) {
  const [action, setAction] = useState<Action>();
  const [notice, setNotice] = useState("");
  const panel = <>
    {notice && <p className="portal-notice" role="status">{notice}</p>}
    {action && <ActionDialog action={action} context={context} dismiss={() => setAction(undefined)}
      onSaved={() => { setNotice("The API accepted this update. Check the latest status below."); setAction(undefined); context.retry(); }} />}
  </>;
  return { setAction, panel };
}

function UrgencyOptions() {
  return <>{(["low", "normal", "high", "critical"] as const).map((item) =>
    <option key={item} value={item}>{label(item)}</option>)}</>;
}

function Activity({ entries }: { entries: Schemas["PortalActivity"][] }) {
  if (!entries.length) return <Feedback title="No activity recorded" />;
  return <ol className="audit-timeline">
    {entries.map((entry) => <li key={entry.subject_id + ":" + entry.operation_id}>
      <time dateTime={entry.at}>{date(entry.at)}</time> <small>(server time)</small>
      <strong>{label(entry.kind)} · {entry.entity_id}</strong>
      <p>{entry.subject_id}{entry.quantity != null && " · Quantity " + entry.quantity}
        {entry.urgency && " · " + label(entry.urgency)}</p>
      {entry.note && <p className="muted">{entry.note}</p>}
    </li>)}
  </ol>;
}

function DemandActions({ demand, api, setAction }: {
  demand: Schemas["MapDemand"]; api: Api; setAction: SetAction;
}) {
  return <details className="portal-details">
    <summary>Update requirement or report a shortage</summary>
    <form className="workflow-form" onSubmit={(event) => {
      const input = dataFrom(event);
      const body: Schemas["DemandRevision"] = {
        operation_id: crypto.randomUUID(), expected_version: demand.version,
        quantity: Number(input.get("quantity")), urgency: input.get("urgency") as Schemas["Urgency"],
      };
      setAction({ title: "Update this requirement?", details: "The new quantity must cover stock already committed.",
        submit: () => api.request("POST /api/v1/portal/shelter/requests/{demand_id}", { params: { demand_id: demand.id }, body }) });
    }}>
      <div className="portal-fields">
        <label>Requested quantity<input required name="quantity" type="number" inputMode="numeric"
          min={demand.requested_quantity - demand.outstanding_quantity} step="1" defaultValue={demand.requested_quantity} /></label>
        <label>Urgency<select name="urgency" defaultValue={demand.urgency}><UrgencyOptions /></select></label>
      </div>
      <Button type="submit">Review requirement changes</Button>
    </form>
    <form className="workflow-form" onSubmit={(event) => {
      const input = dataFrom(event);
      const body = {
        operation_id: crypto.randomUUID(), expected_version: demand.version,
        quantity: Number(input.get("quantity")), note: String(input.get("note")).trim(),
      };
      setAction({ title: "Report this shortage?", details: "The coordinator will see your report alongside the current stock records.",
        submit: () => api.request("POST /api/v1/portal/shelter/requests/{demand_id}/shortage", { params: { demand_id: demand.id }, body }) });
    }}>
      <div className="portal-fields">
        <label>Units missing<input required name="quantity" type="number" inputMode="numeric" min="1"
          max={demand.requested_quantity} step="1" /></label>
        <label>Shortage note<input required name="note" maxLength={200} /></label>
      </div>
      <Button type="submit" disabled={demand.requested_quantity === 0}>Review shortage report</Button>
    </form>
  </details>;
}

export function ShelterPortal({ context }: { context: PageContext }) {
  const { data, error } = useResource(context.api, loadShelter, context.authenticated && context.online, context.refresh);
  const { panel, setAction } = usePortalActions(context);
  if (!data || !context.online) return <PortalState context={context} error={error} />;
  const names = new Map(data.resources.map((item) => [item.id, item.name + " (" + item.unit + ")"]));
  return <div className="workspace-stack">
    {panel}
    <Card title={data.shelter.name} icon="home" extra={<Badge>Synthetic demo</Badge>}>
      <div className="card-body"><form className="workflow-form" onSubmit={(event) => {
        const input = dataFrom(event);
        const body: Schemas["DemandRequest"] = {
          operation_id: crypto.randomUUID(), resource_id: String(input.get("resource")),
          quantity: Number(input.get("quantity")), urgency: input.get("urgency") as Schemas["Urgency"],
          deadline_hours: Number(input.get("deadline")),
        };
        setAction({ title: "Submit resource requirement?", details: body.quantity + " units · " + label(body.urgency) + " urgency.",
          submit: () => context.api.request("POST /api/v1/portal/shelter/requests", { body }) });
      }}>
        <h3>New resource requirement</h3>
        <div className="portal-fields">
          <label>Resource<select required name="resource" defaultValue="">
            <option value="">Select resource</option>{data.resources.map((item) =>
              <option key={item.id} value={item.id}>{names.get(item.id)}</option>)}</select></label>
          <label>Quantity<input required name="quantity" type="number" inputMode="numeric" min="1" step="1" /></label>
          <label>Urgency<select name="urgency" defaultValue="normal"><UrgencyOptions /></select></label>
          <label>Needed within (hours)<input required name="deadline" type="number" inputMode="numeric" min="1" max="168" defaultValue="24" /></label>
        </div>
        <Button type="submit" variant="primary">Review new requirement</Button>
      </form></div>
    </Card>
    <Card title="Requests and fulfillment" icon="box">
      {data.demands.length ? <div className="portal-list">{data.demands.map((item) =>
        <article key={item.id} className="portal-item">
          <div className="portal-item-title"><h3>{names.get(item.resource_id) ?? item.resource_id}</h3>
            <Badge tone={item.urgency === "critical" ? "danger" : item.urgency === "high" ? "warning" : "neutral"}>{label(item.urgency)}</Badge></div>
          <dl className="detail-grid">
            <div><dt>Requested</dt><dd>{item.requested_quantity}</dd></div>
            <div><dt>Unallocated</dt><dd>{item.outstanding_quantity}</dd></div>
            <div><dt>Allocated, not delivered</dt><dd>{pendingDeliveryQuantity(item)}</dd></div>
            <div><dt>Physically delivered</dt><dd>{item.fulfilled_quantity}</dd></div>
          </dl>
          <DemandActions key={item.version} demand={item} api={context.api} setAction={setAction} />
        </article>)}</div> : <Feedback title="No resource requirements" />}
    </Card>
    <Card title="Expected deliveries and receipts" icon="truck">
      {data.deliveries.length ? <div className="portal-list">{data.deliveries.map((item) =>
        <article key={item.id} className="portal-item">
          <div className="portal-item-title"><h3>{item.quantity} · {names.get(item.resource_id) ?? item.resource_id}</h3>
            <StatusBadge status={item.status} /></div>
          <p className="muted">Allocation {item.id}</p>
          <DeliveryTiming delivery={item} />
          {item.received_quantity == null && item.status === "completed" && <details className="portal-details">
              <summary>Confirm receipt or report missing units</summary>
              <form className="workflow-form" onSubmit={(event) => {
                const input = dataFrom(event);
                const body: Schemas["ReceiptConfirmation"] = {
                  operation_id: crypto.randomUUID(), expected_version: item.version,
                  received_quantity: Number(input.get("quantity")), note: String(input.get("note")).trim() || null,
                };
                setAction({ title: "Confirm this receipt?", details: body.received_quantity + " of " + item.quantity + " units received.",
                  submit: () => context.api.request("POST /api/v1/portal/shelter/deliveries/{allocation_id}/receipt",
                    { params: { allocation_id: item.id }, body }) });
              }}>
                <div className="portal-fields"><label>Units received<input name="quantity" required type="number" inputMode="numeric"
                  min="0" max={item.quantity} step="1" defaultValue={item.quantity} /></label>
                  <label>Receipt note (optional)<input name="note" maxLength={200} /></label></div>
                <Button type="submit">Review receipt</Button>
              </form>
            </details>}
        </article>)}</div> : <Feedback title="No deliveries have been assigned" />}
    </Card>
    <Card title="Request and receipt history" icon="history"><Activity entries={data.activity} /></Card>
  </div>;
}

function VolunteerJob({ context, local, onTerminal }: {
  context: PageContext; local: boolean; onTerminal: (operationId: string) => void;
}) {
  const [result, setResult] = useState<PortalActionResult>();
  const [failure, setFailure] = useState<unknown>();
  const [running, setRunning] = useState(false);
  const id = context.operationId;
  const valid = /^[a-z0-9][a-z0-9_-]{0,63}$/.test(id);
  useEffect(() => {
    if (!context.online || !context.authenticated || !valid) return;
    return pollStatus(
      (signal) => context.api.request("GET /api/v1/portal/volunteer/operations/{operation_id}", {
        params: { operation_id: id }, signal,
      }),
      {
        onUpdate: (operation) => {
          setResult(operation);
          setFailure(undefined);
          if (!operationPending(operation.status)) onTerminal(operation.operation_id);
        },
        onError: setFailure,
      },
    );
  }, [context.api, context.authenticated, context.online, context.refresh, id, onTerminal, valid]);

  async function execute() {
    setRunning(true);
    try {
      setResult(await context.api.request("POST /api/v1/portal/volunteer/operations/{operation_id}/run", {
        params: { operation_id: id },
      }));
      setFailure(undefined);
      context.retry();
    } catch (issue) {
      setFailure(issue);
    } finally {
      setRunning(false);
    }
  }
  return <Card title="Availability or disruption operation" icon="pulse">
    <div className="card-body" aria-live="polite">
      {!valid ? <p role="alert">The operation ID is invalid.</p>
        : failure !== undefined ? <ErrorNotice error={failure} retry={context.retry} signIn={context.signIn} />
        : result ? <div className="portal-item-title"><span>{result.operation_id}</span><StatusBadge status={result.status} /></div>
          : <Feedback title="Checking operation status…" busy />}
      {result?.error_code && <p role="alert">{label(result.error_code)}</p>}
      {local && result && operationPending(result.status) && <Button disabled={running} onClick={execute}>
        {running ? "Running…" : "Run or resume locally"}
      </Button>}
    </div>
  </Card>;
}

export function VolunteerPortal({ context }: { context: PageContext }) {
  const [before, setBefore] = useState<number>();
  const handled = useRef(new Set<string>());
  const onTerminal = useCallback((operationId: string) => {
    if (handled.current.has(operationId)) return;
    handled.current.add(operationId);
    context.retry();
  }, [context.retry]);
  const read = useCallback((api: Api, signal: AbortSignal) => api.request("GET /api/v1/portal/volunteer",
    { signal, query: before ? { before_version: before } : undefined }), [before]);
  const { data, error } = useResource(context.api, read, context.authenticated && context.online, context.refresh);
  const { panel, setAction } = usePortalActions(context);
  if (!data || !context.online) return <PortalState context={context} error={error} />;
  const state = data.volunteer.availability ?? "unknown";
  const sites = new Map([...data.warehouses, ...data.shelters].map((item) => [item.id, item.name]));
  sites.set(data.volunteer.id, data.volunteer.name);
  const carrying = data.current.some((entry) => entry.commitments.some((item) => item.status === "in_transit"));
  const hasReserved = data.current.some((entry) => entry.commitments.some((item) => item.status === "reserved"));

  function enqueueDisruption(allocationId?: string, reason?: string) {
    if (!data) return;
    const body = {
      operation_id: crypto.randomUUID(), expected_version: data.availability_version,
      expected_plan_version: data.plan_version, allocation_id: allocationId, reason,
    };
    setAction({
      title: allocationId ? "Report an assignment disruption?" : "Mark yourself unavailable?",
      details: "The planner will evaluate the change. Keep any collected cargo in your custody and contact the coordinator.",
      submit: async () => {
        const operation = await context.api.request("POST /api/v1/portal/volunteer/disruptions", { body });
        window.location.hash = pageUrl("volunteers", operation.operation_id);
      },
    });
  }

  function custody(item: Schemas["RouteCommitment"], action: "collect" | "deliver") {
    if (!data) return;
    const body = custodyCommand(crypto.randomUUID(), data.operational_time, item);
    setAction({
      title: action === "collect" ? "Confirm collection?" : "Confirm delivery?",
      details: (action === "collect" ? "Confirm only after taking custody of this stock."
        : "Confirm only after handing this stock to the assigned shelter.") + " This demo uses the scenario clock.",
      submit: () => context.api.request("POST /api/v1/reservations/{batch_id}/{action}", {
        params: { batch_id: item.batch_id, action }, body,
      }),
    });
  }

  return <div className="workspace-stack">
    {panel}
    <Card title={data.volunteer.name} icon="people" extra={<Badge>Synthetic demo</Badge>}>
      <div className="card-body portal-item-title">
        <div className="inline-badges"><StatusBadge status={state} />
          {(hasReserved || carrying) && <Badge>Assigned stock</Badge>}</div>
        {state === "unavailable"
          ? <Button disabled={carrying} onClick={() => {
            const body = { operation_id: crypto.randomUUID(), expected_version: data.availability_version };
            setAction({ title: "Return to available?", details: "The planner can consider you for future assignments.",
              submit: () => context.api.request("POST /api/v1/portal/volunteer/available", { body }) });
          }}>Return to available</Button>
          : <Button onClick={() => enqueueDisruption()}>Mark unavailable</Button>}
      </div>
    </Card>
    {data.recovery.length > 0 && <>
      <RecoveryAlerts incidents={data.recovery} />
      <p className="portal-notice">Keep collected cargo in your custody and contact the coordinator. Confirm delivery only after a verified handoff at the assigned shelter.</p>
    </>}
    {context.operationId && <VolunteerJob key={context.operationId} context={context}
      local={data.local_execution} onTerminal={onTerminal} />}
    <Card title="Current delivery assignments" icon="truck">
      {data.current.length ? <div className="portal-list">{data.current.map((item) =>
        <article key={item.route.vehicle_id} className="portal-item">
          <div className="portal-item-title"><h3>{item.route.vehicle_id}</h3>
            <StatusBadge status={assignmentStatus(item)} /></div>
          <p className="muted">Vehicle capacity {(item.route.capacity_grams / 1000).toLocaleString("en-IN")} kg</p>
          <ol className="portal-stops">{item.route.stops.map((stop, index) =>
            <li key={index}>{label(stop.kind)} · {sites.get(stop.site_id) ?? stop.site_id}</li>)}</ol>
          {item.commitments.map((booking) => {
            const action = custodyAction(booking.status, item.disabled);
            return <section key={booking.batch_id} className="portal-booking">
            <div className="portal-item-title"><strong>{booking.allocation.resource_id} · {booking.allocation.quantity}</strong>
              <StatusBadge status={booking.status} /></div>
            <div className="portal-buttons">
              {action && <Button variant="primary" onClick={() => custody(booking, action)}>
                {action === "collect" ? "Confirm collection" : "Confirm delivery"}
              </Button>}
            </div>
            {(booking.status === "reserved" || booking.status === "in_transit") && <details className="portal-details">
              <summary>Report disruption</summary>
              <form className="workflow-form" onSubmit={(event) => {
                const input = dataFrom(event);
                enqueueDisruption(booking.allocation.id, String(input.get("reason")).trim());
              }}>
                <label>What changed?<input name="reason" required maxLength={200} /></label>
                <Button type="submit">Review disruption</Button>
              </form>
            </details>}
            </section>;
          })}
        </article>)}</div> : <Feedback title="No current assignments" />}
    </Card>
    <Card title="Assignment history" icon="history">
      {data.history.length ? <div className="portal-list">{data.history.map((assignment) =>
        <details className="portal-item" key={assignment.plan_version + ":" + assignment.route.route.vehicle_id}>
          <summary>Plan {assignment.plan_version} · {assignment.route.route.vehicle_id}</summary>
          <RouteDetails entry={assignment.route} names={sites} resources={new Map()} historical />
        </details>)}</div> : <Feedback title="No assignments in this history page" />}
      {(before !== undefined || data.next_before_version != null) && <div className="card-footer pagination">
        <Button disabled={before === undefined} onClick={() => setBefore(undefined)}>Latest</Button>
        <Button disabled={data.next_before_version == null}
          onClick={() => setBefore(data.next_before_version ?? undefined)}>Older plans</Button>
      </div>}
    </Card>
  </div>;
}

export function PortalOversight({ context }: { context: PageContext }) {
  const { data, error } = useResource(context.api, loadOversight, context.authenticated && context.online, context.refresh);
  if (!data || !context.online) return <PortalState context={context} error={error} />;
  const volunteers = new Map(data.volunteers.map((row) => [row.id, row.name]));
  const shelters = new Map(data.shelters.map((row) => [row.id, row.name]));
  const resources = new Map(data.resources.map((row) => [row.id, row.name]));
  return <div className="workspace-stack">
    <RecoveryAlerts incidents={data.recovery} />
    <Card title="Shortages requiring review" icon="alert">
      {data.reports.length > 0 && <p className="card-body muted">Contact the reporting shelter to reconcile its recorded shortfall.</p>}
      <Activity entries={data.reports} />
    </Card>
    <Card title="Shelter requests and fulfillment" icon="home">
      <DataTable caption="Shelter requests and fulfillment" headers={["Shelter", "Resource", "Urgency", "Requested", "Unallocated", "Allocated, not delivered", "Delivered"]}
        rows={data.demands.map((row) => ({ id: row.id, cells: [shelters.get(row.shelter_id) ?? row.shelter_id,
          resources.get(row.resource_id) ?? row.resource_id, label(row.urgency), row.requested_quantity,
          row.outstanding_quantity, pendingDeliveryQuantity(row), row.fulfilled_quantity] }))} />
    </Card>
    <Card title="Volunteer availability and disruptions" icon="people">
      <DataTable caption="Volunteer availability" headers={["Volunteer", "Availability", "Current vehicle"]}
        rows={data.volunteers.map((row) => ({ id: row.id, cells: [row.name, <StatusBadge status={row.availability ?? "unknown"} />,
          data.routes.find((entry) => entry.route.volunteer_id === row.id)?.route.vehicle_id ?? "—"] }))} />
      <DataTable caption="Volunteer disruption operations" headers={["Operation", "Volunteer", "Status"]}
        rows={data.volunteer_jobs.map((row) => ({ id: row.operation_id, cells: [
          row.operation_id, volunteers.get(row.volunteer_id) ?? row.volunteer_id, <StatusBadge status={row.status} />,
        ] }))} />
    </Card>
    <Card title="Delivery lifecycle" icon="truck">
      <DataTable caption="Current delivery lifecycle" headers={["Allocation", "Shelter", "Volunteer", "Quantity", "Custody"]}
        rows={data.routes.flatMap((entry) => entry.commitments.map((row) => ({ id: row.batch_id, cells: [
          row.allocation.id, shelters.get(row.allocation.shelter_id) ?? row.allocation.shelter_id,
          volunteers.get(entry.route.volunteer_id) ?? entry.route.volunteer_id,
          row.allocation.quantity, <StatusBadge status={row.status} />,
        ] })))} />
    </Card>
    <Card title="Recent collection and delivery activity" icon="history">
      <DataTable caption="Recent collection and delivery activity" headers={["Operation", "Action", "Resource", "Scenario event time"]}
        rows={data.custody_log.map((row) => ({ id: row.inventory_id + ":" + row.operation_id,
          cells: [row.operation_id, label(row.kind), row.resource_id, date(row.recorded_at)] }))} />
    </Card>
    <Card title="Recent portal activity" icon="history"><Activity entries={data.activity} /></Card>
  </div>;
}
