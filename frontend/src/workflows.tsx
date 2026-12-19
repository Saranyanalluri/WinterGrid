import { useRef, useState } from "react";
import type { FormEvent } from "react";
import type { Api } from "./api/client";
import type { Schemas } from "./api/contract";
import { useResource } from "./hooks";
import type { Snapshot } from "./mapModel";
import { pageUrl } from "./navigation";
import type { PageContext } from "./pages";
import { Badge, Button, Card, DataTable, ErrorNotice, Feedback, Modal, StatusBadge, label } from "./ui";

export const loadSnapshot = (api: Api, signal: AbortSignal) =>
  api.request("GET /api/v1/operations-map", { signal });

export function useOperations(context: PageContext) {
  return useResource(context.api, loadSnapshot,
    context.authenticated && context.online && context.role === "coordinator", context.refresh);
}

export type EventInput =
  | { type: "volunteer.unavailable"; volunteer: string }
  | { type: "demand.urgency.changed"; demand: string; urgency: Schemas["Urgency"] }
  | { type: "travel.changed"; origin: string; destination: string; closed: boolean }
  | { type: "reservation.released"; batch: string };

export function disruptionPayload(snapshot: Snapshot, id: string, input: EventInput): Schemas["Disruption"] {
  const next = (stream: string) => (snapshot.event_versions[stream] ?? 0) + 1;
  const common = {
    schema_version: 1 as const, timestamp: snapshot.operational_time, event_id: id, correlation_id: id,
  };
  let event: Schemas["Disruption"]["event"];
  switch (input.type) {
    case "volunteer.unavailable":
      event = { ...common, event_type: input.type, aggregate_id: input.volunteer,
        aggregate_version: next("volunteer/" + input.volunteer), payload: "unavailable" };
      break;
    case "demand.urgency.changed":
      event = { ...common, event_type: input.type, aggregate_id: input.demand,
        aggregate_version: next(input.type + "/" + input.demand), payload: input.urgency };
      break;
    case "travel.changed":
      event = { ...common, event_type: input.type, aggregate_id: input.origin,
        aggregate_version: next("travel/" + input.origin + "/" + input.destination),
        payload: { origin: input.origin, destination: input.destination, closed: input.closed } };
      break;
    case "reservation.released":
      event = { ...common, event_type: input.type, aggregate_id: input.batch,
        aggregate_version: next(input.type + "/" + input.batch), payload: "cancel" };
      break;
  }
  return { operation_id: id, expected_plan_version: snapshot.plan.version, event };
}

function Submission({ context, title, details, submit, onDismiss }: {
  context: PageContext; title: string; details: string;
  submit: () => Promise<Schemas["OperationView"]>; onDismiss: () => void;
}) {
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);

  async function confirm() {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError(undefined);
    try {
      await submit();
      onDismiss();
    } catch (issue) {
      setError(issue);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return <Modal title={title} onDismiss={() => { if (!lock.current) onDismiss(); }}>
    <p className="muted">{details}</p>
    {error !== undefined && <ErrorNotice error={error} signIn={context.signIn} />}
    <div className="dialog-actions">
      <Button disabled={busy} onClick={onDismiss}>Cancel</Button>
      <Button variant="primary" disabled={busy || !context.online} onClick={confirm}>
        {busy ? "Submitting…" : "Confirm submission"}
      </Button>
    </div>
  </Modal>;
}

const urgencyRank: Record<string, number> = { critical: 0, high: 1, normal: 2, low: 3 };

/** Pick request IDs most-urgent first, capped at the API's 50-request limit. */
export function urgencyFirst(
  rows: readonly { id: string; urgency: string }[], levels?: readonly string[], limit = 50,
) {
  return rows.filter((row) => !levels || levels.includes(row.urgency))
    .map((row, index) => ({ row, index }))
    .sort((a, b) => (urgencyRank[a.row.urgency] ?? 9) - (urgencyRank[b.row.urgency] ?? 9) || a.index - b.index)
    .slice(0, limit).map(({ row }) => row.id);
}

export function PlanWorkflow({ snapshot, context }: { snapshot: Snapshot; context: PageContext }) {
  const [chosen, setChosen] = useState<string[]>([]);
  const [draft, setDraft] = useState<Schemas["InitialPlan"]>();
  const requested = snapshot.demands.filter((item) => item.outstanding_quantity > 0);
  const selected = chosen.filter((id) => requested.some((row) => row.id === id));
  const names = new Map(snapshot.shelters.map((item) => [item.id, item.name]));
  const resources = new Map(snapshot.resources.map((item) => [item.id, item.name]));

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected.length || snapshot.plan.version !== 1) return;
    setDraft({ operation_id: crypto.randomUUID(), expected_plan_version: snapshot.plan.version, demand_ids: selected });
  }

  return <Card title="Generate initial delivery plan" icon="truck">
    {snapshot.plan.version !== 1 ? <Feedback title="A plan has already been published">
      Use <a className="text-link" href={pageUrl("disruptions")}>Disruption Center</a> to request changes to the active plan.
    </Feedback> : !requested.length ? <Feedback title="No requests with unallocated units" />
      : <form className="card-body workflow-form" onSubmit={review}>
        <fieldset><legend>Select up to 50 requests with unallocated units</legend>
          <div className="quick-select" role="group" aria-label="Quick selection">
            <Button onClick={() => setChosen(urgencyFirst(requested, ["critical", "high"]))}>Critical and high</Button>
            <Button onClick={() => setChosen(urgencyFirst(requested))}>All by urgency</Button>
            <Button variant="quiet" disabled={!selected.length} onClick={() => setChosen([])}>Clear</Button>
          </div>
          <div className="request-options">{requested.map((row) =>
            <label key={row.id} className="request-option">
              <input type="checkbox" checked={selected.includes(row.id)}
                disabled={!selected.includes(row.id) && selected.length >= 50}
                onChange={(event) => setChosen(event.target.checked ? [...selected, row.id] : selected.filter((key) => key !== row.id))} />
              <span>{names.get(row.shelter_id) ?? row.shelter_id} · {resources.get(row.resource_id) ?? row.resource_id}
                <small>{row.outstanding_quantity} units to allocate · {label(row.urgency)} urgency</small></span>
            </label>,
          )}</div>
        </fieldset>
        <div className="workflow-actions"><span className="muted">{selected.length} selected</span>
          <Button variant="primary" type="submit" disabled={!selected.length || !context.online}>Review plan request</Button></div>
      </form>}
    {draft && <Submission title="Submit initial plan?" context={context}
      details={"Generate a plan for " + draft.demand_ids.length + " requests against plan version " + draft.expected_plan_version + "."}
      onDismiss={() => setDraft(undefined)}
      submit={async () => {
        const operation = await context.api.request("POST /api/v1/plans", { body: draft });
        window.location.hash = pageUrl("plans", operation.operation_id);
        return operation;
      }} />}
  </Card>;
}

export function DisruptionWorkflow({ snapshot, context }: { snapshot: Snapshot; context: PageContext }) {
  const [kind, setKind] = useState<EventInput["type"]>("volunteer.unavailable");
  const [draft, setDraft] = useState<Schemas["Disruption"]>();
  const sites = [...snapshot.warehouses, ...snapshot.shelters];
  const reservations = snapshot.routes.flatMap((route) => route.commitments).filter((item) => item.status === "reserved");
  const activeVolunteers = snapshot.volunteers.filter((item) => item.availability !== "unavailable");
  const names = new Map(snapshot.shelters.map((item) => [item.id, item.name]));
  const resources = new Map(snapshot.resources.map((item) => [item.id, item.name]));
  const [invalidLeg, setInvalidLeg] = useState(false);

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const read = (name: string) => String(fields.get(name) ?? "");
    let input: EventInput;
    if (kind === "volunteer.unavailable") input = { type: kind, volunteer: read("volunteer") };
    else if (kind === "demand.urgency.changed") input = { type: kind, demand: read("demand"), urgency: read("urgency") as Schemas["Urgency"] };
    else if (kind === "reservation.released") input = { type: kind, batch: read("batch") };
    else {
      const origin = read("origin");
      const destination = read("destination");
      if (origin === destination) { setInvalidLeg(true); return; }
      input = { type: kind, origin, destination, closed: read("leg-action") === "close" };
    }
    setDraft(disruptionPayload(snapshot, crypto.randomUUID(), input));
  }

  return <Card title="Submit a disruption" icon="activity">
    <form className="card-body workflow-form" onSubmit={review} onChange={() => setInvalidLeg(false)}>
      <label>Event type<select value={kind} onChange={(event) => setKind(event.target.value as EventInput["type"])}>
        <option value="volunteer.unavailable">Volunteer unavailable</option>
        <option value="demand.urgency.changed">Change shelter demand urgency</option>
        <option value="travel.changed">Close or reopen a directed travel leg</option>
        <option value="reservation.released">Release an uncollected reservation</option>
      </select></label>
      {kind === "volunteer.unavailable" && <label>Volunteer<select name="volunteer" required defaultValue="">
        <option value="">Choose a volunteer</option>{activeVolunteers.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.id}</option>)}
      </select></label>}
      {kind === "demand.urgency.changed" && <div className="workflow-fields">
        <label>Shelter request<select name="demand" required defaultValue="">
          <option value="">Choose a request</option>{snapshot.demands.map((item) =>
            <option key={item.id} value={item.id}>{names.get(item.shelter_id) ?? item.shelter_id} · {resources.get(item.resource_id) ?? item.resource_id} ({item.urgency})</option>)}
        </select></label>
        <label>New urgency<select name="urgency" required defaultValue=""><option value="">Choose urgency</option>
          {["low", "normal", "high", "critical"].map((level) => <option key={level} value={level}>{label(level)}</option>)}
        </select></label>
      </div>}
      {kind === "travel.changed" && <div className="workflow-fields">
        {["origin", "destination"].map((field) => <label key={field}>{label(field)}
          <select name={field} required defaultValue="" aria-invalid={invalidLeg} aria-describedby={invalidLeg ? "invalid-leg" : undefined}>
            <option value="">Choose a site</option>{sites.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select></label>)}
        <label>Directed leg action<select name="leg-action"><option value="close">Close</option><option value="open">Reopen</option></select></label>
      </div>}
      {invalidLeg && <p role="alert" id="invalid-leg">Choose two different sites for the directed leg.</p>}
      {kind === "reservation.released" && <label>Reserved batch<select name="batch" required defaultValue="">
        <option value="">Choose an uncollected batch</option>{reservations.map((item) =>
          <option key={item.batch_id} value={item.batch_id}>{item.batch_id}</option>)}
      </select></label>}
      <div className="workflow-actions"><span className="muted">Current plan version {snapshot.plan.version}</span>
        <Button variant="primary" type="submit" disabled={!context.online}>Review disruption</Button></div>
    </form>
    {draft && <Submission title="Submit disruption?" context={context}
      details={"The event will be evaluated against plan version " + draft.expected_plan_version + "."}
      onDismiss={() => setDraft(undefined)}
      submit={async () => {
        const operation = await context.api.request("POST /api/v1/disruptions", { body: draft });
        window.location.hash = pageUrl("disruptions", operation.operation_id);
        return operation;
      }} />}
  </Card>;
}

export function solverLabel(status: string | null | undefined) {
  if (!status) return "No solver result";
  if (status.toUpperCase() === "OPTIMAL") return "Optimal · solver proof";
  if (status.toUpperCase() === "FEASIBLE") return "Feasible · proof unavailable";
  return label(status.toLowerCase());
}

export function OperationComparison({ result }: { result: Schemas["ReplanResult"] }) {
  const { before, after } = result;
  const caption = result.event_type === "planning.requested"
    ? "Before and after initial planning" : "Before and after disruption";
  const rows = [
    ["Covered units", before.covered, after.covered],
    ["Requested units", before.requested, after.requested],
    ["Weighted unmet demand", before.weighted_unmet, after.weighted_unmet],
    ["Estimated route distance (km)", (before.travel_metres / 1000).toFixed(1), (after.travel_metres / 1000).toFixed(1)],
  ];
  return <div className="comparison">
    <p>Plan version {result.previous_version} → {result.new_version} · {result.assignment_changes ?? 0} assignment changes</p>
    <p className="muted">Coverage includes planned commitments and completed quantities. Distances use the planning matrix.</p>
    <DataTable caption={caption} headers={["Measure", "Before", "After"]}
      rows={rows.map((cells) => ({ id: String(cells[0]), cells }))} />
    <dl className="detail-grid">
      <div><dt>Allocation solver</dt><dd>{solverLabel(result.allocation_status)}</dd></div>
      <div><dt>Routing solver</dt><dd>{solverLabel(result.routing_status)}</dd></div>
      <div><dt>Decision explanation</dt><dd><code>{result.explanation}</code></dd></div>
    </dl>
    <h3>Preserved commitments</h3>
    {result.preserved_commitments?.length
      ? <ul className="commitment-list">{result.preserved_commitments.map((id) => <li key={id}><Badge tone="success">{id}</Badge></li>)}</ul>
      : <p className="muted">No preserved batch IDs were reported for this operation.</p>}
  </div>;
}
