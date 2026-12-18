import { expect, test, vi } from "vitest";
import { apiPath } from "./apiUrl";

test("uses the local proxy without an API origin", () => {
  expect(apiPath("/api/health")).toBe("/api/health");
});

test("uses the configured HTTPS API base without duplicate slashes", () => {
  vi.stubEnv("VITE_API_BASE_URL", "https://example.test/");
  expect(apiPath("/api/health")).toBe(
    "https://example.test/api/health",
  );
});
