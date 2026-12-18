import { useEffect, useState } from "react";
import type { Api } from "./api/client";

export function useResource<T>(
  api: Api,
  load: (api: Api, signal: AbortSignal) => Promise<T>,
  enabled: boolean,
  refresh = 0,
) {
  const [value, setValue] = useState<{ data?: T; error?: unknown }>({});
  useEffect(() => {
    setValue({});
    if (!enabled) return;
    const controller = new AbortController();
    load(api, controller.signal)
      .then((data) => { if (!controller.signal.aborted) setValue({ data }); })
      .catch((error) => { if (!controller.signal.aborted) setValue({ error }); });
    return () => controller.abort();
  }, [api, enabled, load, refresh]);
  return enabled ? value : {};
}

export function useOnline() {
  const [online, setOnline] = useState(() => typeof window === "undefined" || window.navigator.onLine);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  return online;
}
