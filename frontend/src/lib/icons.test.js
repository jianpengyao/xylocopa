import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const FRONTEND = path.resolve(import.meta.dirname, "../..");

describe("icons", () => {
  // The first two load theirs from the CDN, where a missing file shows only on a phone.
  it.each(["vite.config.js", "index.html", "public/push-handler.js"])("every picture %s names is in public/", (file) => {
    const names = fs.readFileSync(path.join(FRONTEND, file), "utf8").match(/(?<=\/)[\w-]+\.(?:png|svg|ico)/g);
    expect(names).not.toBeNull();
    for (const name of names) expect(fs.existsSync(path.join(FRONTEND, "public", name)), name).toBe(true);
  });
});
