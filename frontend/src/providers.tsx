import { useState } from "react";
import type { Api } from "./api/client";
import type { Schemas } from "./api/contract";
import type { Snapshot } from "./mapModel";
import { Badge, Button, Card, ErrorNotice, label } from "./ui";

export function freshness(
  value: { retrieved_at: string; expires_at: string } | null | undefined,
  enabled: boolean,
  now: string,
) {
  if (!enabled) return "Disabled";
  if (!value) return "Unavailable";
  const at = Date.parse(now);
  return Date.parse(value.retrieved_at) <= at && at < Date.parse(value.expires_at) ? "Fresh" : "Stale";
}

const outcomeLabels: Record<Schemas["RefreshResult"]["outcome"], string> = {
  cached: "Using cached provider data.", refreshed: "Provider data refreshed.",
  disabled: "Provider disabled.", rate_limited: "Provider refresh is rate limited.",
  unavailable: "Provider unavailable. The planner uses fresh cached data or its offline defaults.",
  site_limit: "This scenario exceeds the public OSRM site limit. Offline estimates remain available.",
};

const time = (value: string) => new Date(value).toLocaleString("en-IN", {
  timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short",
}) + " IST";

export function ProviderPanel({ snapshot, api }: {
  snapshot: Snapshot; api: Api;
}) {
  const [pending, setPending] = useState<"weather" | "roads">();
  const [message, setMessage] = useState("");
  const [error, setError] = useState<unknown>();
  const [latest, setLatest] = useState<Schemas["ProviderStatus"]>();
  const data = latest && (!snapshot.providers || latest.as_of >= snapshot.providers.as_of)
    ? latest : snapshot.providers;
  if (!data) return null;

  async function sync(kind: "weather" | "roads") {
    if (pending) return;
    setPending(kind);
    setError(undefined);
    try {
      const result = await api.request("POST /api/v1/providers/{kind}/refresh", { params: { kind } });
      setMessage(outcomeLabels[result.outcome]);
      setLatest(result.status);
    } catch (failure) {
      setError(failure);
    } finally {
      setPending(undefined);
    }
  }

  const weather = freshness(data.weather, data.weather_enabled ?? false, data.as_of);
  const road = freshness(data.roads, data.roads_enabled ?? false, data.as_of);
  return <Card title="Weather and travel inputs" icon="map">
    <div className="provider-grid card-body">
      <section>
        <div className="portal-item-title"><h3>Delhi weather model</h3>
          <Badge tone={weather === "Fresh" ? "success" : weather === "Stale" ? "warning" : "neutral"}>{weather}</Badge></div>
        {data.weather && <p>Feels like {data.weather.apparent_c} °C · {data.weather.temperature_c} °C air · {data.weather.wind_kmh} km/h wind · {data.weather.precipitation_mm} mm precipitation</p>}
        {data.weather && <p className="muted">Model time {time(data.weather.model_time)} · Retrieved {time(data.weather.retrieved_at)}</p>}
        <p className="muted">Cold rule: at or below {data.rules?.apparent_c_at_most ?? 5} °C apparent temperature, raise urgency by {data.rules?.urgency_steps ?? 1} level(s) for new planning.</p>
        {snapshot.plan_weather && <p className="muted">Published plan used the model at {time(snapshot.plan_weather.model_time)} with a {snapshot.plan_weather_rule?.apparent_c_at_most ?? 5} °C threshold.</p>}
        <a className="text-link" href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo</a>
        {data.weather_enabled && <Button disabled={pending !== undefined} onClick={() => void sync("weather")}>Refresh weather</Button>}
      </section>
      <section>
        <div className="portal-item-title"><h3>OSRM road matrix</h3>
          <Badge tone={road === "Fresh" ? "success" : road === "Stale" ? "warning" : "neutral"}>{road}</Badge></div>
        <p>{road === "Fresh" ? "Road-network costs are eligible for new planning." : "New plans use offline Haversine distances and estimated travel times."}</p>
        {data.roads && <p className="muted">Retrieved {time(data.roads.retrieved_at)} · Expires {time(data.roads.expires_at)}</p>}
        <p className="muted">Published routes retain their original basis.</p>
        <a className="text-link" href="https://routing.openstreetmap.de/about.html" target="_blank" rel="noreferrer">OSRM routing and attribution</a>
        {data.roads_enabled && <Button disabled={pending !== undefined} onClick={() => void sync("roads")}>Refresh road matrix</Button>}
      </section>
    </div>
    {message && <p className="map-warning" role="status">{message}</p>}
    {pending && <p className="map-warning" role="status">Refreshing {label(pending)}…</p>}
    {error !== undefined && <ErrorNotice error={error} />}
  </Card>;
}

export function roadLabel(basis?: Schemas["RouteBasis"]) {
  switch (basis?.method) {
    case "osrm": return "OSRM road-network estimate";
    case "haversine": return "Offline Haversine estimate";
    default: return "Planning matrix estimate";
  }
}
