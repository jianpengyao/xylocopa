import { describe, it, expect, beforeEach } from "vitest";
/* global process */
import fs from "node:fs";
import path from "node:path";
import { applyPalette, getPaletteId, selectPalette, PRESETS, DEFAULT_PALETTES } from "./themes";

const CSS = fs.readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");
const HTML = fs.readFileSync(path.resolve(process.cwd(), "index.html"), "utf8");

// The tokens of one palette, as they stand in index.css.
function tokens(id) {
  const block = CSS.match(new RegExp(`^\\.theme-${id} \\{([\\s\\S]*?)^\\}`, "m"))[1];
  return Object.fromEntries([...block.matchAll(/--(?:color-)?([\w-]+):\s*(#[0-9a-f]{6});/g)].map((m) => [m[1], m[2]]));
}

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const over = (top, ground, alpha) => top.map((v, i) => v * alpha + ground[i] * (1 - alpha));
function luminance(color) {
  const [r, g, b] = color.map((v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// Text in one of our colors with an opacity ("text-body/70"), wherever the code has one.
const ON_PURPOSE = ["faint/40", "faint/60"]; // a pencil that is in use, and days that are over
const SRC = path.resolve(process.cwd(), "src");
const PALE = [...new Set(fs.readdirSync(SRC, { recursive: true })
  .filter((f) => /\.jsx$/.test(f) && !/\.test/.test(f))
  .flatMap((f) => fs.readFileSync(path.join(SRC, f), "utf8").match(/(?<![\w-])text-(heading|body|label|dim|faint|hint|ghost)\/\d+/g) || []))]
  .map((name) => name.slice(5)).filter((name) => !ON_PURPOSE.includes(name))
  .map((name) => [name.split("/")[0], Number(name.split("/")[1])]);

describe.each(["cream", "pine"])("the colors of %s", (id) => {
  const t = tokens(id);
  const c = (name) => rgb(name.startsWith("#") ? name : t[name]);
  const TEXT = ["accent", "ok", "danger", "attn-text", "amber-400", "amber-500", "orange-400",
    "emerald-400", "red-400", "red-300", "blue-400", "indigo-400", "violet-400", "purple-400"];
  // The grades that only a light page uses for text ("text-red-600 dark:text-red-400").
  if (id === "cream") TEXT.push("amber-700", "emerald-700", "red-600", "blue-600", "violet-600", "purple-600", "purple-700",
    "chart-good-text", "chart-mid-text", "chart-bad-text");
  const pairs = [
    ...["heading", "body", "label", "dim", "faint", "hint", "gray-400", "zinc-400"]
      .flatMap((name) => ["page", "surface", "input", "elevated"].map((ground) => [name, ground])),
    ["zinc-500", "page"], ["zinc-500", "surface"],
    ...TEXT.flatMap((name) => [[name, "page"], [name, "surface"]]),
    ["accent-ink", "accent"], ["attn-ink", "attn"], ["bubble-ink", "bubble"], ["bubble-dim", "bubble"],
    ...["amber-600", "green-600", "red-500", "red-600", "gray-600", "zinc-600", "violet-600"].map((ground) => ["#ffffff", ground]),
  ];

  it.each(pairs)("%s can be read on %s", (text, ground) => {
    expect(contrast(c(text), c(ground))).toBeGreaterThanOrEqual(4.5);
  });

  it.each(TEXT)("%s can be read on a chip of its own color", (name) => {
    const tint = name === "attn-text" ? "attn" : name;
    expect(contrast(c(name), over(c(tint), c("surface"), 0.15))).toBeGreaterThanOrEqual(4.5);
  });

  it.each(PALE)("%s at %i% can be read on a card", (name, percent) => {
    expect(contrast(over(c(name), c("surface"), percent / 100), c("surface"))).toBeGreaterThanOrEqual(4.5);
  });

  it.each(["ring-hover", "warn"])("%s stands out from a card", (name) => {
    expect(contrast(c(name), c("surface"))).toBeGreaterThanOrEqual(3);
  });

  it("has dots that stand out from a card", () => {
    expect(contrast(rgb(t["ok-fill"] || t.ok), c("surface"))).toBeGreaterThanOrEqual(3);
    expect(contrast(c("accent"), c("surface"))).toBeGreaterThanOrEqual(3);
  });

  it("is the same in the picker", () => {
    const { core } = PRESETS.find((p) => p.id === id);
    for (const [name, color] of Object.entries(core)) expect(color).toBe(t[name]);
  });
});

describe("the palette of a device", () => {
  beforeEach(() => { localStorage.clear(); document.documentElement.className = ""; });

  it("is Cream or Pine when nobody has picked one", () => {
    expect([getPaletteId("light"), getPaletteId("dark")]).toEqual(["cream", "pine"]);
    applyPalette("dark");
    expect(document.documentElement.className).toBe("dark theme-pine");
  });

  it("stays the one that was picked, the stock ones too", () => {
    for (const id of ["light", "dark", "nord"]) {
      selectPalette(id);
      expect(getPaletteId(id === "light" ? "light" : "dark")).toBe(id);
    }
    selectPalette("light");
    expect(document.documentElement.className).toBe("");
  });

  it("is the same before the first paint", () => {
    expect(HTML).toContain(`(base==="dark"?"${DEFAULT_PALETTES.dark}":"${DEFAULT_PALETTES.light}")`);
    expect(HTML).toContain(`(base==="dark"?"${tokens("pine").page}":"${tokens("cream").page}")`);
  });
});
