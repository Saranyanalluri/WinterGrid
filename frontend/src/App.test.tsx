import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";
import { App } from "./App";

test("renders the WinterGrid landing page and initial API status", () => {
  const html = renderToStaticMarkup(<App />);
  expect(html).toContain(">WinterGrid</h1>");
  expect(html).toContain('role="status"');
  expect(html).toContain("Checking API…");
});
