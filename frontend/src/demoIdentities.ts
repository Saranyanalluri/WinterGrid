import type { Role } from "./navigation";

export type DemoIdentity = { role: Role; subject: string; label: string; token: string };

const roles = new Set<Role>(["coordinator", "shelter", "volunteer"]);

/**
 * Parse the persona list that `scripts/dev.py demo` passes to the Vite dev server.
 * Invalid or missing input yields no personas, so the normal token form remains the only path.
 */
export function parseDemoIdentities(raw: string | undefined): DemoIdentity[] {
  if (!raw) return [];
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) return [];
    return value.filter((item): item is DemoIdentity => typeof item === "object" && item !== null
      && roles.has((item as DemoIdentity).role)
      && typeof (item as DemoIdentity).token === "string" && (item as DemoIdentity).token.length >= 32
      && typeof (item as DemoIdentity).subject === "string"
      && typeof (item as DemoIdentity).label === "string").slice(0, 20);
  } catch {
    return [];
  }
}

// Demo personas exist only on the local Vite dev server. Production builds drop this branch.
export const demoIdentities: DemoIdentity[] = import.meta.env.DEV
  ? parseDemoIdentities(import.meta.env.VITE_DEMO_IDENTITIES)
  : [];
