import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { App } from "./App";
import { ErrorNotice, Feedback } from "./ui";

test("renders the operational shell, navigation and pending API state", () => {
  const html = renderToStaticMarkup(<App />);
  expect(html).toContain("WinterGrid");
  expect(html).toContain("Every blanket. Where it matters most.");
  expect(html).toContain("Checking API");
  expect(html).toContain('aria-current="page"');
  expect(html).toContain("Skip to main content");
  expect(html).toContain("Operational data requires sign-in");
  expect(html).toContain('aria-label="Primary"');
  expect(html).toContain('<span class="visually-hidden" role="status">Signed out</span>');
  expect(html).not.toContain('class="notifications"');
});

test("uses accessible loading and alert semantics", () => {
  const html = renderToStaticMarkup(<Feedback title="Loading" busy />);
  expect(html).toContain('role="status"');
  expect(html).toContain('aria-busy="true"');
  expect(renderToStaticMarkup(<ErrorNotice error={new Error("private-token")} />)).not.toContain("private-token");
});

test("links to a local ICO served from the Vite public directory", () => {
  const index = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  const icon = readFileSync(new URL("../public/favicon.ico", import.meta.url));
  expect(index).toContain('rel="icon" href="%BASE_URL%favicon.ico"');
  expect(icon.readUInt32LE(0)).toBe(0x00010000);
  expect(icon.readUInt16LE(4)).toBe(1);
  expect(icon.readUInt32LE(14) + icon.readUInt32LE(18)).toBe(icon.length);
});
