import { expect, test } from "vitest";
import { parseDemoIdentities } from "./demoIdentities";

const token = "a".repeat(48);

test("accepts well-formed demo personas from the local launcher", () => {
  const raw = JSON.stringify([
    { role: "coordinator", subject: "local-coordinator", label: "Coordinator", token },
    { role: "volunteer", subject: "volunteer-001", label: "Volunteer 001", token },
  ]);
  expect(parseDemoIdentities(raw).map((item) => item.subject)).toEqual(["local-coordinator", "volunteer-001"]);
});

test("ignores missing, malformed or unsafe persona input", () => {
  expect(parseDemoIdentities(undefined)).toEqual([]);
  expect(parseDemoIdentities("not json")).toEqual([]);
  expect(parseDemoIdentities("{}")).toEqual([]);
  expect(parseDemoIdentities(JSON.stringify([
    { role: "admin", subject: "x", label: "Admin", token },
    { role: "shelter", subject: "shelter-001", label: "Shelter", token: "short" },
  ]))).toEqual([]);
});
