import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";
import { Refused, browser, button, buttons, fakeServer, openApp, settle, tap } from "../lib/fakeServer.testutil";
import freshReload from "../lib/freshReload";
import PageHeader from "./PageHeader";
import UpdateSettings from "./UpdateSettings";

vi.mock("../lib/freshReload", () => ({ default: vi.fn() }));

const RELEASE = { version: "1.1.0", date: "2026-12-26T10:00:00Z", url: "https://example.com/v1.1.0", notes: "### New\n\n- Updates come by themselves." };
const NONE = { version: "1.0.1", releases: [], looked_at: Date.now() / 1000 - 7200, error: "", auto: false, off: false, run: null };
const ONE = { ...NONE, releases: [RELEASE] };
const working = (step, by = "you") => ({ state: "working", version: "1.1.0", before: "1.0.1", step, by, why: "" });

let server;
const show = async (status, routes = {}) => {
  server = fakeServer({ "GET /api/updates": status, ...routes });
  await openApp({ "/": <><PageHeader title="Chats" /><UpdateSettings /></> }, "/");
  await settle(2000);
};
const text = () => document.body.textContent;
const toggle = () => document.querySelector('[role="switch"]');

beforeEach(() => {
  browser();
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  freshReload.mockClear();
});

describe("Updates", () => {
  it("says that this is the newest version, and looks again when asked", async () => {
    await show(NONE, { "POST /api/updates/look": ONE });
    expect(text()).toContain("Tidier 1.0.1The newest version. Checked 2h ago.");
    expect(buttons("Update now")).toHaveLength(0);
    expect(buttons("OK")).toHaveLength(1);
    await tap(button("Check now"));
    expect(text()).toContain("Tidier 1.1.0 is outYou have 1.0.1.");
    expect(buttons("Check now")).toHaveLength(0);
  });

  it("says why it couldn't look", async () => {
    await show({ ...NONE, error: "Could not resolve host" }, { "POST /api/updates/look": () => { throw new Refused(500, "broken"); } });
    expect(text()).toContain("Couldn't ask GitHub: Could not resolve host");
    await tap(button("Check now"));
    expect(document.querySelector("[role=alert]").textContent).toBe("Couldn't check: broken");
  });

  it("shows a new version in the header, and what is new in it", async () => {
    await show({ ...NONE, releases: [RELEASE, { ...RELEASE, version: "1.0.2", notes: "- A small repair." }] });
    expect(button("Update").title).toBe("Tidier 1.1.0 is out");
    expect(text()).not.toContain("Updates come by themselves.");
    await tap(button("What's new"));
    expect(text()).toContain("Updates come by themselves.");
    expect(text()).toContain("A small repair.");
  });

  it("follows the update through the restart, and then loads the new page", async () => {
    await show(ONE, { "POST /api/updates/install": () => (server.routes["GET /api/updates"] = { ...ONE, run: working("") }) });
    await tap(button("Update now"));
    expect(server.asked("POST /api/updates/install")[0].body).toEqual({ version: "1.1.0" });
    expect(text()).toContain("Updating to 1.1.0Asking GitHub… You can keep working.");
    expect(buttons("Update now")).toHaveLength(0);
    server.routes["GET /api/updates"] = { ...ONE, run: working("Building the page") };
    await settle(2000);
    expect(text()).toContain("Building the page…");

    server.offline = true;
    await settle(4000);
    expect(text()).toContain("Restarting. Tidier will be back in a moment.");
    expect(freshReload).not.toHaveBeenCalled();
    server.offline = false;
    server.routes["GET /api/updates"] = { ...NONE, version: "1.1.0", run: working("Checking that everything works") };
    await settle(2000);
    expect(freshReload).toHaveBeenCalledTimes(1);
  });

  it("says so when it doesn't come back", async () => {
    await show({ ...ONE, run: working("Restarting as 1.1.0") });
    server.offline = true;
    await settle(2000);
    await settle(3 * 60000);
    expect(text()).toContain("Restarting. Tidier will be back in a moment.");
    await settle(60000);
    expect(text()).toContain("Tidier hasn't come back yet. On its computer, ./tidier check says why.");
    server.offline = false;
    await settle(4000);
    expect(text()).toContain("Restarting as 1.1.0…");
  });

  it("says that the version before is back", async () => {
    await show({ ...ONE, run: { state: "back", version: "1.1.0", before: "1.0.1", why: "The server didn't answer.", bad: ["1.1.0"] } });
    expect(text()).toContain("It didn't work here, so 1.0.1 is back, and nothing is lost. The server didn't answer. More is in logs/update.log.");
    expect(buttons("OK")).toHaveLength(1); // the header doesn't ask for it any more
    expect(buttons("Try again")).toHaveLength(1);
  });

  it("says what stood in the way", async () => {
    await show({ ...ONE, auto: true, run: { state: "failed", version: "1.1.0", why: "The disk is too full." } });
    expect(text()).toContain("It couldn't be installed. The disk is too full.");
    expect(buttons("Update")).toHaveLength(1); // it would have come by itself, but now the user is needed
    expect(buttons("Try again")).toHaveLength(1);
  });

  it("switches updates by itself on", async () => {
    await show(ONE, { "POST /api/updates/auto": ({ body }) => ({ ...ONE, auto: body.enabled }) });
    expect(toggle().getAttribute("aria-checked")).toBe("false");
    await tap(toggle());
    expect(toggle().getAttribute("aria-checked")).toBe("true");
    expect(text()).toContain("You have 1.0.1. It installs itself at a quiet moment.");
    expect(buttons("OK")).toHaveLength(1); // nothing left to do for the user
    expect(buttons("Update now")).toHaveLength(1);
  });

  it("leaves a big step to the user", async () => {
    await show({ ...ONE, auto: true, releases: [{ ...RELEASE, version: "2.0.0", big: true }] });
    expect(text()).toContain("This is a big step, so it waits for you.");
    expect(buttons("Update")).toHaveLength(1);
  });

  it("gets a version ready while nobody asked for it", async () => {
    await show({ ...ONE, auto: true, run: working("Building the page", "itself") });
    expect(text()).toContain("Getting 1.1.0 readyBuilding the page…");
  });

  it("links to what is new after an update", async () => {
    await show({ ...NONE, version: "1.1.0", run: { state: "done", version: "1.1.0", before: "1.0.1", url: RELEASE.url } });
    expect(document.querySelector(`a[href="${RELEASE.url}"]`).textContent).toBe("What's new");
  });

  it("stays quiet when .env turns it off", async () => {
    await show({ ...NONE, looked_at: null, off: true });
    expect(toggle().disabled).toBe(true);
    expect(text()).toContain("Turned off by TIDIER_UPDATES in .env.");
    expect(buttons("Check now")).toHaveLength(0);
  });

  it("offers another try when its state can't be loaded", async () => {
    await show(() => { throw new Refused(500, "Database is locked"); });
    expect(text()).toContain("Couldn't load it: Database is locked");
    server.routes["GET /api/updates"] = NONE;
    await tap(button("Retry"));
    expect(text()).toContain("Tidier 1.0.1");
  });
});
