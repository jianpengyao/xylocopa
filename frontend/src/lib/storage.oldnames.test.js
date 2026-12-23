import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
/* global process */
import fs from "node:fs";
import path from "node:path";
import { fillBrand, named } from "./brand";

// What a browser stored under the names the app had before. The keys stand here as
// they are in those browsers: a rename must not touch this file. The scripts come from
// index.html, and the app's own code reads the result.

const HTML = fillBrand(fs.readFileSync(path.resolve(process.cwd(), "index.html"), "utf8"));
const [, START, RECOVERY] = [...HTML.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);

const OLD = {
  "xylocopa-theme": "dark",
  "xylocopa-muted-agents": '["aaaa1111bbbb"]',
  "xylocopa-push-device": '{"agents_enabled":false}',
  "xy:device-id": "device-of-xylocopa",
  "xy:palette-dark": "nord",
  "xy:themecolor-dark": "#2e3440",
  "xy:text-scale": "1.2",
  "xy:eink-mode": "1",
  "xy.skillUsage": '{"review":1}',
  "ah:last-route": "/agents/aaaa1111bbbb",
  "ah-cv-v4": "1",
  "draft:chat:aaaa1111bbbb": "not sent yet",
  "cc-auth-token": "token",
};

let unregister, caches, location;

async function openPage() {
  document.documentElement.className = "";
  document.head.innerHTML = '<meta name="theme-color" content="">';
  unregister = vi.fn(async () => true);
  caches = { keys: vi.fn(async () => []), delete: vi.fn() };
  location = { reload: vi.fn() };
  const navigator = { serviceWorker: { getRegistrations: async () => [{ unregister }] } };
  new Function("navigator", "caches", "location", START)(navigator, caches, location);
  await new Promise((r) => setTimeout(r));
}

const store = (keys) => Object.entries(keys).forEach(([key, value]) => localStorage.setItem(key, value));

beforeEach(() => {
  vi.resetModules();
  localStorage.clear();
  sessionStorage.clear();
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
});
afterEach(() => { vi.unstubAllGlobals(); });

describe("settings stored under a previous name", () => {
  it("are there under the present name", async () => {
    store(OLD);
    await openPage();
    expect((await import("./api")).deviceId()).toBe("device-of-xylocopa");
    expect((await import("./notifications")).isAgentMuted("aaaa1111bbbb")).toBe(true);
    const { getBase, getPaletteId } = await import("./themes");
    expect([getBase(), getPaletteId("dark")]).toEqual(["dark", "nord"]);
    expect((await import("./textScale")).getTextScale()).toBe(1.2);
    expect((await import("./einkMode")).getEinkMode()).toBe(true);
    const { APP_SHORT, named } = await import("./brand");
    expect(localStorage.getItem(named("last-route"))).toBe("/agents/aaaa1111bbbb");
    expect(localStorage.getItem(`${APP_SHORT}.skillUsage`)).toBe('{"review":1}');
  });

  it("count before the first paint", async () => {
    store(OLD);
    await openPage();
    expect(document.documentElement).toHaveClass("dark", "theme-nord");
    expect(document.querySelector("meta").content).toBe("#2e3440");
  });

  it("stay where they are, and drafts and the login are not touched", async () => {
    store(OLD);
    await openPage();
    for (const [key, value] of Object.entries(OLD)) expect(localStorage.getItem(key)).toBe(value);
    expect(Object.keys(localStorage).filter((key) => /^(draft|cc-auth)/.test(key))).toHaveLength(2);
  });

  it("are taken over from AgentHive, too, where nothing newer is there", async () => {
    store({ "agenthive-theme": "dark", "agenthive-muted-agents": '["cccc2222dddd"]', "xylocopa-muted-agents": OLD["xylocopa-muted-agents"] });
    await openPage();
    expect((await import("./themes")).getBase()).toBe("dark");
    const { isAgentMuted } = await import("./notifications");
    expect([isAgentMuted("aaaa1111bbbb"), isAgentMuted("cccc2222dddd")]).toEqual([true, false]);
  });

  it("do not come back after they were changed or switched off", async () => {
    store(OLD);
    await openPage();
    const { named } = await import("./brand");
    const { getEinkMode, setEinkMode } = await import("./einkMode");
    const { getBase, selectPalette } = await import("./themes");
    setEinkMode(false);
    selectPalette("light");
    localStorage.removeItem(named("last-route"));
    await openPage();
    expect([getEinkMode(), getBase(), localStorage.getItem(named("last-route"))]).toEqual([false, "light", null]);
  });

  it("are copied without the caches, which make room when the storage is full", async () => {
    store({ ...OLD, "xy:agent-brief-cache:v1": "B".repeat(100), "ah:agent-brief-cache:v1": "B".repeat(100) });
    await openPage();
    expect(Object.keys(localStorage).filter((key) => key.includes("-cache"))).toHaveLength(2);

    const setItem = Storage.prototype.setItem;
    const full = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (key, value) {
      if (Object.keys(this).some((k) => k.includes("-cache"))) throw new DOMException("full", "QuotaExceededError");
      return setItem.call(this, key, value);
    });
    const { safeSetItem } = await import("./safeStorage");
    expect(safeSetItem("draft:chat:x", "text")).toBe(true);
    full.mockRestore();
    expect(localStorage.getItem("xy:device-id")).toBe("device-of-xylocopa");
  });

  it("find room when the old caches have filled the storage", async () => {
    store({ ...OLD, [named("agent-brief-cache:v1")]: "new" });
    sessionStorage.setItem("xy:attn-chat:v1", '[{"id":"1","text":"hi"}]');
    let cache = "";
    for (let size = 2 ** 22; size >= 1; size /= 2) { // to the last character
      try { localStorage.setItem("xy:agent-brief-cache:v1", cache + "B".repeat(size)); cache += "B".repeat(size); } catch { /* too much */ }
    }
    expect(() => localStorage.setItem("x", "")).toThrow("quota");
    await openPage();
    expect((await import("./api")).deviceId()).toBe("device-of-xylocopa");
    expect((await import("./notifications")).isAgentMuted("aaaa1111bbbb")).toBe(true);
    expect((await import("./textScale")).getTextScale()).toBe(1.2);
    expect(document.documentElement).toHaveClass("dark", "theme-nord");
    for (const [key, value] of Object.entries(OLD)) expect(localStorage.getItem(key)).toBe(value);
    expect(Object.keys(localStorage).filter((key) => key.includes("-cache"))).toEqual([named("agent-brief-cache:v1")]);
    expect((await import("../components/attention/chatStore")).loadTranscript()).toHaveLength(1);
  });

  it("take the conversation of an open tab along", async () => {
    sessionStorage.setItem("xy:attn-chat:v1", '[{"id":"1","text":"hi"}]');
    await openPage();
    expect((await import("../components/attention/chatStore")).loadTranscript()).toHaveLength(1);
  });
});

describe("the service worker and its push subscription", () => {
  it("stay on a device that is up to date", async () => {
    store({ "ah-cv-v4": "1" });
    await openPage();
    expect(unregister).not.toHaveBeenCalled();
    expect(location.reload).not.toHaveBeenCalled();
  });

  it("stay also if the storage is too full for the copy", async () => {
    store(OLD);
    const full = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError"); });
    await openPage();
    full.mockRestore();
    expect(unregister).not.toHaveBeenCalled();
  });

  it("are renewed once on a device without the mark", async () => {
    await openPage();
    expect(unregister).toHaveBeenCalledOnce();
    expect(location.reload).toHaveBeenCalledOnce();
    await openPage();
    expect(unregister).not.toHaveBeenCalled();
  });
});

describe("marks of the old service worker's offline page", () => {
  it("are cleared and reported when the app has loaded", () => {
    vi.useFakeTimers();
    sessionStorage.setItem("xy-offline-probe-ok", "1");
    sessionStorage.setItem("xy-offline-bounces", "1");
    localStorage.setItem("xy-offline-diag", '{"first":1,"last":5001,"probes":3}');
    document.body.innerHTML = '<div id="root"><p>app</p></div>';
    const win = new EventTarget();
    const sendBeacon = vi.fn(() => true);
    new Function("window", "navigator", RECOVERY)(win, { sendBeacon });
    win.dispatchEvent(new Event("load"));
    expect(sessionStorage).toHaveLength(0);
    vi.advanceTimersByTime(3000);
    vi.useRealTimers();
    expect(sendBeacon).toHaveBeenCalledOnce();
    expect(localStorage.getItem("xy-offline-diag")).toBeNull();
  });
});
