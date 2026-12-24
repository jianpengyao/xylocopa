import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

let undelivered;
/** The page starts: nothing is left but what was stored. */
async function load() {
  vi.resetModules();
  undelivered = await import("./undelivered.js");
}
beforeEach(async () => {
  localStorage.clear();
  await load();
});

const offline = () => Promise.reject(new Error("Failed to fetch"));
const texts = (chat) => renderHook(() => undelivered.useUndelivered(chat)).result.current.map((m) => m.content);

describe("undelivered messages", () => {
  it("are shown in their chat only, and again after a reload", async () => {
    const { result } = renderHook(() => undelivered.useUndelivered("a"));
    await act(async () => { expect(await undelivered.deliver("a", "one", offline)).toBe(false); });
    await act(async () => { await undelivered.deliver("a", "two", offline); });
    expect(result.current.map((m) => m.content)).toEqual(["one", "two"]);
    expect(texts("b")).toEqual([]);

    act(() => undelivered.dropUndelivered("a", [result.current[0]]));
    expect(result.current.map((m) => m.content)).toEqual(["two"]);
    await load();
    expect(texts("a")).toEqual(["two"]);
    expect(texts("b")).toEqual([]);
  });

  it("are the ones on their way, too, if the app was closed before the answer", async () => {
    undelivered.deliver("a", "sent on the train", () => new Promise(() => {}));
    expect(texts("a")).toEqual([]); // still on its way
    await load();
    expect(texts("a")).toEqual(["sent on the train"]);
  });

  it("keep their id when they are sent again, so the server knows them", async () => {
    const sent = [];
    const send = (answer) => async (id) => { sent.push(id); return answer(); };
    await undelivered.deliver("a", "one", send(offline));
    await load();
    const [left] = renderHook(() => undelivered.useUndelivered("a")).result.current;
    expect(await undelivered.deliver("a", "one", send(async () => {}), left)).toBe(true);
    expect(sent).toEqual([left.id, left.id]);
    expect(left.id).toMatch(/^[0-9a-f]{12}$/);
    expect(texts("a")).toEqual([]);
  });

  it("leave nothing behind when they arrive", async () => {
    expect(await undelivered.deliver("a", "one", async () => {})).toBe(true);
    expect(texts("a")).toEqual([]);
    expect(localStorage.length).toBe(0);
  });

  it("have the time of the server, like the messages around them", async () => {
    const { calibrate } = await import("./serverTime.js");
    calibrate(new Date(Date.now() - 60_000).toISOString()); // the clock of this device is a minute ahead
    await undelivered.deliver("a", "one", offline);
    const [message] = renderHook(() => undelivered.useUndelivered("a")).result.current;
    expect(Date.now() - new Date(message.created_at)).toBeGreaterThan(59_000);
  });

  it("are shown also if the storage is full", async () => {
    const full = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });
    vi.spyOn(console, "warn").mockImplementation(() => {});
    await undelivered.deliver("a", "one", offline);
    expect(texts("a")).toEqual(["one"]);
    full.mockRestore();
  });
});
