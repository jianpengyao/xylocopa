import { describe, expect, it } from "vitest";
import { createFreshFetch } from "./freshFetch";

/** A request that is answered when the test says so. */
function request() {
  let answer, fail;
  const promise = new Promise((resolve, reject) => { answer = resolve; fail = reject; });
  return { send: () => promise, answer, fail };
}

describe("an answer that was on its way while events came", () => {
  it("has what they said, for a list and for a single record", async () => {
    const fresh = createFreshFetch(), list = request(), one = request();
    const both = [fresh.fetch(list.send), fresh.fetch(one.send)];
    fresh.told("a1", { status: "EXECUTING", unread_count: 0 });
    fresh.told("a1", { unread_count: 2 });
    list.answer([{ id: "a1", name: "One", status: "IDLE" }, { id: "a2", status: "IDLE" }]);
    one.answer({ id: "a1", name: "One", status: "IDLE" });
    const a1 = { id: "a1", name: "One", status: "EXECUTING", unread_count: 2 };
    expect(await Promise.all(both)).toEqual([[a1, { id: "a2", status: "IDLE" }], a1]);
  });

  it("knows nothing of events from before the request or after the answer", async () => {
    const fresh = createFreshFetch();
    fresh.told("a1", { status: "EXECUTING" });
    expect(await fresh.fetch(async () => ({ id: "a1", status: "IDLE" }))).toEqual({ id: "a1", status: "IDLE" });
    fresh.told("a1", { status: "EXECUTING" });
    expect(await fresh.fetch(async () => ({ id: "a1", status: "STOPPED" }))).toEqual({ id: "a1", status: "STOPPED" });
  });

  it("is passed on as it is when it is no record, and so is an error", async () => {
    const fresh = createFreshFetch(), lost = request();
    expect(await fresh.fetch(async () => null)).toBeNull();
    const answer = fresh.fetch(lost.send);
    fresh.told("a1", { status: "EXECUTING" });
    lost.fail(new Error("Failed to fetch"));
    await expect(answer).rejects.toThrow("Failed to fetch");
  });
});
