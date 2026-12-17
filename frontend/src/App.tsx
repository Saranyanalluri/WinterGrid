import { useEffect, useState } from "react";

export function App() {
  const [status, setStatus] = useState("Checking API…");

  useEffect(() => {
    const request = new AbortController();
    fetch("/api/health", { signal: request.signal })
      .then(async (response) => {
        const health = response.ok ? await response.json() : null;
        setStatus(health?.service === "wintergrid" && health?.status === "ok"
          ? "API connected"
          : "API unavailable");
      })
      .catch(() => {
        if (!request.signal.aborted) setStatus("API unavailable");
      });
    return () => request.abort();
  }, []);

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-4xl flex-col justify-center px-6 py-16 sm:px-12">
      <div className="border-l-2 border-teal-300 pl-6 sm:pl-9">
        <p className="text-sm font-semibold tracking-widest text-teal-200 uppercase">
          Delhi winter relief
        </p>
        <h1 className="mt-3 text-5xl font-semibold tracking-tight sm:text-7xl">WinterGrid</h1>
        <p role="status" className="mt-6 text-base text-slate-300">
          {status}
        </p>
      </div>
    </main>
  );
}
