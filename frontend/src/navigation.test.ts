import { expect, test } from "vitest";
import { pageUrl, readLocation, roleFromToken, visiblePages } from "./navigation";

test("filters views by role without using the role as an API grant", () => {
  expect(visiblePages("coordinator")).toHaveLength(10);
  expect(visiblePages("shelter").map((page) => page.id)).toEqual(["map", "shelters"]);
  expect(visiblePages("volunteer").map((page) => page.id)).toEqual(["map", "volunteers", "plans"]);
});

test("restores an operation ID from a bookmark", () => {
  expect(readLocation(pageUrl("plans", "plan-42"))).toEqual({ page: "plans", operation: "plan-42" });
  expect(readLocation("")).toEqual({ page: "command", operation: "" });
});

test("reads a supported role hint from JWT payloads without requiring it for opaque tokens", () => {
  const hint = (...groups: string[]) =>
    "header." + btoa(JSON.stringify({ "cognito:groups": groups })) + ".signature";
  const token = hint("wintergrid-shelter-shelter-001");
  expect(roleFromToken(token)).toBe("shelter");
  expect(roleFromToken(hint("wintergrid-coordinator", "wintergrid-shelter-shelter-001"))).toBeUndefined();
  expect(roleFromToken("opaque-credential")).toBeUndefined();
});
