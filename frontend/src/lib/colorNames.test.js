import { describe, it, expect } from "vitest";
/* global process */
import fs from "node:fs";
import path from "node:path";

// Tailwind leaves out every class of a color that it does not know, without a
// word. The names of our palettes stand in "@theme reference" of index.css.
const SRC = path.resolve(process.cwd(), "src");
const CSS = fs.readFileSync(path.join(SRC, "index.css"), "utf8");
const CODE = fs.readdirSync(SRC, { recursive: true })
  .filter((f) => /\.jsx?$/.test(f) && !/\.test|testutil/.test(f))
  .map((f) => fs.readFileSync(path.join(SRC, f), "utf8")).join("\n");

const names = (css) => [...css.matchAll(/--color-([a-z][a-z-]*):/g)].map((m) => m[1]);
const known = names(CSS.match(/@theme reference \{[^}]*\}/)[0]);
const ours = names(CSS.match(/^:root \{[\s\S]*?^\}/m)[0]).sort((a, b) => b.length - a.length);
const PROPERTY = "bg|text|border(?:-[tblryx])?|ring|divide|from|to|via|placeholder|fill|stroke|outline|decoration|caret";
const used = new Set([...CODE.matchAll(new RegExp(`(?<![\\w-])(?:${PROPERTY})-(${ours.join("|")})(?![\\w-])`, "g"))].map((m) => m[1]));

describe("the colors of the palettes", () => {
  it("are found in the code", () => {
    expect(ours).toEqual(expect.arrayContaining(["dim", "edge", "surface"]));
    expect(used.size).toBeGreaterThan(15);
  });

  it.each([...used])("%s is known to Tailwind", (name) => {
    expect(known).toContain(name);
  });
});
