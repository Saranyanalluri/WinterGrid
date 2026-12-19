export type Role = "coordinator" | "shelter" | "volunteer";
export type Session = { token: string; role: Role; name?: string };

export function roleFromToken(token: string): Role | undefined {
  try {
    const payload = token.split(".")[1];
    const raw: unknown = JSON.parse(atob(payload.replaceAll("-", "+").replaceAll("_", "/")));
    const groups = (raw as { "cognito:groups"?: unknown })?.["cognito:groups"];
    if (!Array.isArray(groups)) return undefined;
    const roles = groups.flatMap((group): Role[] => {
      if (group === "wintergrid-coordinator") return ["coordinator"];
      if (typeof group !== "string") return [];
      if (group.startsWith("wintergrid-shelter-")) return ["shelter"];
      if (group.startsWith("wintergrid-volunteer-")) return ["volunteer"];
      return [];
    });
    return roles.length === 1 ? roles[0] : undefined;
  } catch {
    return undefined;
  }
}

export const pages = [
  { id: "command", title: "Command Center", icon: "grid", roles: ["coordinator"], group: "Operations" },
  { id: "map", title: "Operations Map", icon: "map", roles: ["coordinator", "shelter", "volunteer"], group: "Operations" },
  { id: "inventory", title: "Inventory", icon: "box", roles: ["coordinator"], group: "Operations" },
  { id: "shelters", title: "Shelters", icon: "home", roles: ["coordinator", "shelter"], group: "Operations" },
  { id: "volunteers", title: "Volunteers", icon: "people", roles: ["coordinator", "volunteer"], group: "Operations" },
  { id: "plans", title: "Delivery Plans", icon: "truck", roles: ["coordinator", "volunteer"], group: "Operations" },
  { id: "disruptions", title: "Disruption Center", icon: "activity", roles: ["coordinator"], group: "Operations" },
  { id: "audit", title: "Audit History", icon: "history", roles: ["coordinator"], group: "Oversight" },
  { id: "analytics", title: "Analytics", icon: "chart", roles: ["coordinator"], group: "Oversight" },
  { id: "oversight", title: "Portal Oversight", icon: "activity", roles: ["coordinator"], group: "Oversight" },
] as const;

export type Page = typeof pages[number];
export type PageId = Page["id"];

export function visiblePages(role?: Role): Page[] {
  return pages.filter((page) => !role || (page.roles as readonly Role[]).includes(role));
}

export function readLocation(hash: string) {
  const [path, query] = hash.replace(/^#\/?/, "").split("?", 2);
  return { page: path || "command", operation: new URLSearchParams(query).get("operation") ?? "" };
}

export function pageUrl(id: PageId, operation?: string) {
  return "#/" + id + (operation ? "?" + new URLSearchParams({ operation }).toString() : "");
}
