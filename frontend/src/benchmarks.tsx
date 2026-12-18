import { useState } from "react";
import type { Schemas } from "./api/contract";
import { Badge, DataTable, label } from "./ui";

type Group = Schemas["BenchmarkGroup"];
const names: Record<string, string> = { fifo: "FIFO", wintergrid: "WinterGrid" };
const views = {
  "end-to-end": "Allocation and routing",
  disruption: "Disruption strategies",
  "fixed-allocations": "Transport scarcity diagnostic",
} as const;
const number = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 });
const display = (value?: number) => value === undefined ? "—" : number.format(value);
const outcome = (record: Record<string, number>) => Object.entries(record)
  .map(([status, n]) => `${label(status)} (${n})`).join(", ");

export function benchmarkGroups(report: Schemas["BenchmarkReport"], comparison: Group["comparison"],
  workload: string, event: string) {
  return report.summary.filter((group) => group.comparison === comparison
    && group.workload === workload && (!event || group.event === event));
}

export function BenchmarkComparison({ report }: { report: Schemas["BenchmarkReport"] }) {
  const [comparison, setComparison] = useState<Group["comparison"]>("end-to-end");
  const [workload, setWorkload] = useState("");
  const [event, setEvent] = useState("");
  const options = report.summary.filter((group) => group.comparison === comparison);
  const workloads = [...new Set(options.map((group) => group.workload))];
  const selected = workload || workloads[0];
  const events = [...new Set(options.filter((group) => group.workload === selected).flatMap((group) => group.event ?? []))];
  const selectedEvent = event || events[0] || "";
  const rows = benchmarkGroups(report, comparison, selected, selectedEvent);
  const largest = Math.max(1, ...rows.map((group) => group.stats.urgency_weighted_unmet?.median ?? 0));
  return <div className="card-body benchmark-results">
    <div className="inline-badges"><Badge>Synthetic benchmark</Badge><Badge>{report.version}</Badge></div>
    <p className="muted">Seeds {report.seeds.join(", ")} · {report.run_count} recorded attempts · {report.travel}.</p>
    <div className="map-tools">
      <label className="inline-select">Comparison
        <select value={comparison} onChange={(change) => {
          setComparison(change.currentTarget.value as Group["comparison"]); setWorkload(""); setEvent("");
        }}>{Object.entries(views).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select>
      </label>
      <label className="inline-select">Workload
        <select value={selected} onChange={(change) => { setWorkload(change.currentTarget.value); setEvent(""); }}>
          {workloads.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select>
      </label>
      {events.length > 0 && <label className="inline-select">Disruption
        <select value={selectedEvent} onChange={(change) => setEvent(change.currentTarget.value)}>
          {events.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select>
      </label>}
    </div>
    <h3>Median urgency-weighted unmet demand</h3>
    <ul className="benchmark-bars">{rows.map((group) => {
      const value = group.stats.urgency_weighted_unmet?.median;
      const name = names[group.method] ?? label(group.method);
      return <li key={group.method}><span>{name}</span>
        {value !== undefined && <meter aria-label={name + " weighted unmet demand"} value={value} max={largest} />}
        <strong>{display(value)}</strong>
      </li>;
    })}</ul>
    <p className="muted">Lower unmet demand is better. Coverage is planned. Dashes indicate unavailable measurements.</p>
    <DataTable caption="Medians and run outcomes"
      headers={["Method", "Planned coverage", "Critical shelters fully covered", "Fairness", "Travel km", "Time / range (s)", "Validation and statuses"]}
      rows={rows.map((group) => {
        const s = group.stats;
        const time = s.wall_seconds;
        return { id: group.method, cells: [
          names[group.method] ?? label(group.method), display(s.covered?.median) + " / " + display(s.requested?.median),
          display(s.critical_shelters_full?.median) + " / " + display(s.critical_shelters_total?.median),
          s.fairness_bps ? display(s.fairness_bps.median / 100) + "%" : "—",
          s.travel_metres ? display(s.travel_metres.median / 1000) : "—",
          <div>
            {time ? display(time.median) + " (" + display(time.min) + "–" + display(time.max) + ")" : "—"}
            {(s.allocation_seconds || s.routing_seconds) && <small className="commitment-ids">
              Allocation {display(s.allocation_seconds?.median)} · Routing {display(s.routing_seconds?.median)}
            </small>}
          </div>,
          <div>{group.validated}/{group.runs} validated · {outcome(group.dispositions)}
            <small className="commitment-ids">Allocation {outcome(group.allocation_statuses)}</small>
            <small className="commitment-ids">Routing {outcome(group.routing_statuses)}</small>
          </div>,
        ] };
      })} />
    {comparison === "disruption" && <DataTable caption="Disruption medians"
      headers={["Strategy", "Assignment changes", "Protected commitments", "Capacity violations", "Deadline violations"]}
      rows={rows.map((group) => ({ id: group.method, cells: [
        label(group.method), display(group.stats.assignment_changes?.median),
        display(group.stats.protected_commitments?.median), display(group.stats.capacity_violations?.median),
        display(group.stats.deadline_violations?.median),
      ] }))} />}
  </div>;
}
