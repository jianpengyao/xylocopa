import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { browser, button, fakeServer, openApp, Refused, settle, tap, writes } from "../../lib/fakeServer.testutil";
import AttentionBubble from "./AttentionBubble";

let server;
const locked = () => { throw new Refused(500, "Database is locked"); };
const planned = { jobs: [{ id: "j1", kind: "reminder", title: "Call the printer", status: "active", next_run_at: "2099-01-01T17:00:00Z" }] };
beforeEach(() => {
  browser();
  server = fakeServer({ "GET /api/attention/jobs": planned });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = async () => {
  const anchor = { left: 300, right: 344, top: 600, bottom: 644, width: 44, height: 44 };
  await openApp({ "/": <AttentionBubble anchor={anchor} fabRef={{ current: null }} onClose={() => {}} /> }, "/");
  await tap(button("jobs"));
  await settle();
};

describe("what the assistant has planned", () => {
  it("isn't called nothing when it couldn't be loaded, and comes after Retry", async () => {
    server.routes["GET /api/attention/jobs"] = locked;
    await open();
    expect(screen.getByText("Couldn't load what is planned: Database is locked")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing planned/)).toBeNull();
    server.routes["GET /api/attention/jobs"] = planned;
    await tap(button("Retry"));
    expect(screen.getByText("Call the printer")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("stays when the server fails while something is changed", async () => {
    await open();
    server.routes["GET /api/attention/jobs"] = locked;
    server.routes["DELETE /api/attention/jobs/:id"] = locked;
    await tap(screen.getByText("Call the printer"));
    await tap(button("Delete"));
    expect(writes(server)).toEqual(["DELETE /api/attention/jobs/j1"]);
    await settle();
    expect(screen.getByText("Call the printer")).toBeInTheDocument();
  });
});
