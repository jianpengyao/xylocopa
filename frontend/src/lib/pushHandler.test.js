import { describe, it, expect, vi, beforeEach } from "vitest";
/* global process */
import fs from "node:fs";
import path from "node:path";
import { fillBrand } from "./brand";

// public/push-handler.js is a classic worker script (no exports). It runs here with the
// parts of a service worker that it uses, as in swNavigation.test.js.
const SCRIPT = fillBrand(fs.readFileSync(path.resolve(process.cwd(), "public/push-handler.js"), "utf8"));
const ORIGIN = "https://100.64.0.10:3000";

let listeners, windows, openWindow, registration, cacheNames, fetchMock;

/** Send an event to the worker and wait until it is done with it. */
async function send(type, event) {
  const work = [];
  listeners[type]({ ...event, waitUntil: (p) => work.push(p) });
  await Promise.all(work);
}
const push = (data) => send("push", { data: { json: () => data } });
const tap = async (data) => {
  const close = vi.fn();
  await send("notificationclick", { notification: { data, close } });
  expect(close).toHaveBeenCalled();
};
/** An open window. The order of `windows` is that of the browser: last focused first. */
const addWindow = (url) => {
  const client = { url: url.startsWith("/") ? ORIGIN + url : url, focus: vi.fn(), postMessage: vi.fn() };
  windows.push(client);
  return client;
};
const acks = () => fetchMock.mock.calls.map(([url, init]) => {
  expect(url).toBe("/api/push/ack");
  return JSON.parse(init.body);
});

beforeEach(() => {
  listeners = {};
  windows = [];
  cacheNames = ["old-assets", "fonts"];
  openWindow = vi.fn();
  fetchMock = vi.fn().mockResolvedValue({ ok: true });
  registration = {
    showNotification: vi.fn().mockResolvedValue(),
    unregister: vi.fn().mockResolvedValue(true),
    pushManager: { getSubscription: vi.fn().mockResolvedValue({ endpoint: "https://push.example/1" }) },
  };
  const self = {
    addEventListener: (type, fn) => { listeners[type] = fn; },
    location: { origin: ORIGIN },
    navigator: { userAgent: "test browser" },
    registration,
  };
  const clients = { matchAll: async () => windows, openWindow };
  const caches = {
    keys: async () => [...cacheNames],
    delete: async (name) => { cacheNames = cacheNames.filter((n) => n !== name); },
  };
  new Function("self", "clients", "caches", "fetch", SCRIPT)(self, clients, caches, fetchMock);
});

describe("a tap on a notification", () => {
  it("goes to the chat in the open app", async () => {
    const app = addWindow("/projects");
    await tap({ url: "/agents/abc" });
    expect(app.focus).toHaveBeenCalled();
    expect(app.postMessage).toHaveBeenCalledWith({ type: "notification-navigate", url: "/agents/abc" });
    expect(openWindow).not.toHaveBeenCalled();
  });

  it("goes to the app also if a tab with a file was used last", async () => {
    const file = addWindow("/api/files/demo/report.pdf");
    const app = addWindow("/agents");
    await tap({ url: "/agents/abc" });
    expect(app.focus).toHaveBeenCalled();
    expect(app.postMessage).toHaveBeenCalledWith({ type: "notification-navigate", url: "/agents/abc" });
    expect(file.focus).not.toHaveBeenCalled();
    expect(openWindow).not.toHaveBeenCalled();
  });

  it("opens the app if there are only other pages", async () => {
    const others = [addWindow("/api/files/demo/report.pdf"), addWindow("about:blank")];
    await tap({ url: "/agents/abc" });
    expect(openWindow).toHaveBeenCalledExactlyOnceWith("/agents/abc");
    for (const other of others) expect(other.focus).not.toHaveBeenCalled();
  });

  it("opens the start page if the notification has no address", async () => {
    await tap(undefined);
    expect(openWindow).toHaveBeenCalledExactlyOnceWith("/");
  });
});

describe("a push message", () => {
  it("is shown with its address, and the server hears that it was", async () => {
    await push({ title: "Login", body: "Done.", url: "/agents/abc", nid: "n1" });
    expect(registration.showNotification).toHaveBeenCalledExactlyOnceWith("Login", expect.objectContaining({
      body: "Done.", data: { url: "/agents/abc", nid: "n1" },
    }));
    expect(acks()).toEqual([expect.objectContaining({
      nid: "n1", shown: true, ua: "test browser", endpoint: "https://push.example/1",
    })]);
  });

  it("is reported as not shown if the browser refuses it", async () => {
    registration.showNotification.mockRejectedValue(new TypeError("no permission"));
    await push({ title: "Login", nid: "n1" });
    expect(acks()).toEqual([expect.objectContaining({ nid: "n1", shown: false })]);
  });

  it("is shown also if it can't be read, or the server can't be told", async () => {
    await send("push", { data: null });
    expect(registration.showNotification).toHaveBeenCalledWith("Xylocopa", expect.objectContaining({
      body: "An agent finished.", data: { url: "/", nid: undefined },
    }));
    expect(fetchMock).not.toHaveBeenCalled(); // nothing to name it by

    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    registration.pushManager.getSubscription.mockRejectedValue(new Error("gone"));
    await push({ title: "Login", nid: "n2" });
    expect(acks()).toEqual([expect.objectContaining({ nid: "n2", shown: true, endpoint: "" })]);
  });

  it("clears the caches and removes the worker on a reset", async () => {
    await push({ type: "reset", nid: "n1" });
    expect(registration.showNotification).toHaveBeenCalledExactlyOnceWith("Xylocopa", expect.objectContaining({
      body: "Reset done — please re-open the app",
    }));
    expect(cacheNames).toEqual([]);
    expect(registration.unregister).toHaveBeenCalled();
    expect(acks()).toEqual([expect.objectContaining({ nid: "n1", shown: true })]);
  });
});
