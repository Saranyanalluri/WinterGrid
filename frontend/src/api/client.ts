import { apiPath } from "../apiUrl";
import type { Endpoints, Schemas } from "./contract";

type Route = keyof Endpoints;
type Input<K extends Route> =
  { signal?: AbortSignal; query?: Endpoints[K]["query"] } &
  (keyof Endpoints[K]["params"] extends never ? { params?: never } : { params: Endpoints[K]["params"] }) &
  (Endpoints[K]["body"] extends never ? { body?: never } : { body: Endpoints[K]["body"] });

const messages: Record<number, string> = {
  401: "The API rejected this session. Sign in again.",
  403: "This account cannot access the requested resource.",
  404: "The API could not find the requested resource.",
  409: "The resource has changed. Refresh and try again.",
  422: "The API rejected the submitted values.",
  429: "The API is busy. Try again shortly.",
  503: "The API is temporarily unavailable.",
};

export class ApiError extends Error {
  constructor(public status: number, public reference?: string) {
    super(status === 0 ? "The network request failed. Check the connection and retry."
      : messages[status] ?? "The API could not complete the request.");
    this.name = "ApiError";
  }

  get transient() {
    return this.status === 0 || this.status === 429 || this.status >= 500;
  }
}

export function createClient(token?: string, transport = fetch) {
  return {
    async request<K extends Route>(
      route: K,
      ...inputs: {} extends Input<K> ? [input?: Input<K>] : [input: Input<K>]
    ): Promise<Endpoints[K]["response"]> {
      const input = inputs[0];
      const [method, pattern] = route.split(" ");
      const params = input?.params as Record<string, string | number> | undefined;
      const path = pattern.replace(/\{(\w+)}/g, (_match, key: string) => {
        if (params?.[key] === undefined) throw new Error("A required path parameter is missing.");
        return encodeURIComponent(params[key]);
      });
      const query = new URLSearchParams();
      for (const [key, value] of Object.entries(input?.query ?? {})) {
        if (value !== undefined) query.set(key, String(value));
      }
      const suffix = query.size ? "?" + query.toString() : "";
      const headers = new Headers({ Accept: "application/json" });
      if (token) headers.set("Authorization", "Bearer " + token);
      if (input?.body !== undefined) headers.set("Content-Type", "application/json");
      let response: Response;
      try {
        response = await transport(apiPath(path + suffix), {
          method,
          headers,
          signal: input?.signal,
          redirect: "error",
          cache: "no-store",
          body: input?.body === undefined ? undefined : JSON.stringify(input.body),
        });
      } catch (error) {
        if (input?.signal?.aborted) throw error;
        throw new ApiError(0);
      }
      const reference = response.headers.get("x-correlation-id") ?? undefined;
      if (!response.ok) throw new ApiError(response.status, reference);
      try {
        return await response.json() as Endpoints[K]["response"];
      } catch {
        throw new ApiError(502, reference);
      }
    },
  };
}

export type Api = ReturnType<typeof createClient>;
export type Operation = Schemas["OperationView"];

export function operationPending(status: Operation["status"]) {
  return status === "pending" || status === "running" || status === "deferred";
}

export function pollOperation(
  api: Api,
  id: string,
  handlers: { onUpdate: (operation: Operation) => void; onError: (error: unknown) => void },
  interval = 3000,
) {
  return pollStatus(
    (signal) => api.request("GET /api/v1/operations/{operation_id}", {
      params: { operation_id: id }, signal,
    }),
    handlers,
    interval,
  );
}

export function pollStatus<T extends { status: Operation["status"] }>(
  request: (signal: AbortSignal) => Promise<T>,
  handlers: { onUpdate: (operation: T) => void; onError: (error: unknown) => void },
  interval = 3000,
) {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let failures = 0;

  async function next() {
    try {
      const operation = await request(controller.signal);
      if (controller.signal.aborted) return;
      failures = 0;
      handlers.onUpdate(operation);
      if (operationPending(operation.status)) timer = setTimeout(next, interval);
    } catch (error) {
      if (controller.signal.aborted) return;
      handlers.onError(error);
      if (error instanceof ApiError && error.transient) {
        failures += 1;
        timer = setTimeout(next, Math.min(30_000, interval * 2 ** Math.min(failures, 4)));
      }
    }
  }
  void next();
  return () => {
    controller.abort();
    clearTimeout(timer);
  };
}
