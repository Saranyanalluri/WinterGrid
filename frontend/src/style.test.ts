import { readFileSync } from "node:fs";
import { expect, test } from "vitest";

const css = readFileSync(new URL("./style.css", import.meta.url), "utf8");

function color(name: string) {
  const hex = css.match(new RegExp("--" + name + ": (#\\w{6});"))?.[1];
  if (!hex) throw new Error("Missing color token " + name);
  return hex;
}

function luminance(hex: string) {
  const components = [1, 3, 5].map((start) => {
    const value = Number.parseInt(hex.slice(start, start + 2), 16) / 255;
    return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  const [red, green, blue] = components;
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrast(first: string, second: string) {
  const luminances = [luminance(first), luminance(second)].sort((a, b) => b - a);
  return (luminances[0] + 0.05) / (luminances[1] + 0.05);
}

test("keeps primary copy, controls and semantic label colors readable", () => {
  for (const [foreground, surface] of [
    [color("text"), color("canvas")],
    [color("muted"), color("surface")],
    [color("accent-ink"), color("accent")],
    [color("green"), "#123329"],
    [color("amber"), "#352b1d"],
    [color("red"), "#39212c"],
  ]) expect(contrast(foreground, surface)).toBeGreaterThanOrEqual(4.5);
});

test("preserves the keyboard focus ring and narrow layouts in the stylesheet", () => {
  expect(css).toMatch(/:focus-visible[\s\S]*?outline: var\(--focus\)/);
  expect(css).toMatch(/@media \(max-width: 960px\)[\s\S]*?\.sidebar, \.breadcrumbs \{ display: none; \}/);
  expect(css).toMatch(/@media \(max-width: 680px\)[\s\S]*?\.dashboard-grid \{ grid-template-columns: minmax\(0, 1fr\); \}/);
  expect(css).toContain(".table-scroll { overflow-x: auto; }");
});
