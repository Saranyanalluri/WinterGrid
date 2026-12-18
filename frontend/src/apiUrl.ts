export function apiPath(path: string, base = import.meta.env.VITE_API_BASE_URL ?? "") {
  return base.trim().replace(/\/+$/, "") + path;
}
