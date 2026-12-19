import { expect, test } from "vitest";
import { walkthrough } from "./pages";

test("walkthrough advances with the published plan version", () => {
  const fresh = walkthrough(1);
  expect(fresh.filter((step) => step.available).map((step) => step.id)).toEqual(["plan"]);
  expect(fresh.some((step) => step.done)).toBe(false);
  const planned = walkthrough(2);
  expect(planned.find((step) => step.id === "plan")?.done).toBe(true);
  expect(planned.every((step) => step.available)).toBe(true);
  expect(walkthrough(3).find((step) => step.id === "disrupt")?.done).toBe(true);
});
