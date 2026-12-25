import { afterEach, describe, expect, it, vi } from "vitest";
import { moveToNamesNow } from "./formerNames";

const RENAMED = [{ name: "store", former_names: ["shop", "stand"] }, { name: "shop-2", former_names: [] }, { name: "plain" }];
const keep = (items) => { localStorage.clear(); for (const [k, v] of Object.entries(items)) localStorage.setItem(k, typeof v === "string" ? v : JSON.stringify(v)); };
const kept = () => Object.fromEntries(Object.keys(localStorage).sort().map((k) => [k, localStorage.getItem(k)]));
afterEach(() => { localStorage.clear(); vi.restoreAllMocks(); });

describe("what the browser keeps by the former name of a project", () => {
  it("goes over to its name now", () => {
    keep({
      "draft:ui:project:shop:tab": "starred", "draft:ui:project:shop:assets:sort": "new", "filebrowser:shop:a1:expanded": ["src"],
      "pref:generateSummary:stand": "true", "draft:new-task:project": "shop",
      "draft:new-task:unsent": [{ id: "1", project: "stand", description: "a" }, { id: "2", project: "plain" }, { id: "3" }],
    });
    moveToNamesNow(RENAMED);
    expect(kept()).toEqual({
      "draft:new-task:project": "store",
      "draft:new-task:unsent": JSON.stringify([{ id: "1", project: "store", description: "a" }, { id: "2", project: "plain" }, { id: "3" }]),
      "draft:ui:project:store:assets:sort": "new", "draft:ui:project:store:tab": "starred",
      "filebrowser:store:a1:expanded": JSON.stringify(["src"]), "pref:generateSummary:store": "true",
    });
  });

  it("doesn't replace what is there by the new name, nor touch other projects", () => {
    keep({ "pref:generateSummary:shop": "true", "pref:generateSummary:store": "false", "pref:generateSummary:shop-2": "true", "draft:chat:shop": "text", "draft:new-task:project": "shop-2" });
    moveToNamesNow(RENAMED);
    expect(kept()).toEqual({ "draft:chat:shop": "text", "draft:new-task:project": "shop-2", "pref:generateSummary:shop-2": "true", "pref:generateSummary:store": "false" });
  });

  it("never keeps the list of projects from loading", () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    keep({ "draft:new-task:unsent": "no list" });
    expect(() => moveToNamesNow(RENAMED)).not.toThrow();
    expect(kept()).toEqual({ "draft:new-task:unsent": "no list" });
  });
});
