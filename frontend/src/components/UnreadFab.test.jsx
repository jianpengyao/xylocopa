import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent } from "@testing-library/react";
import { browser, button, fakeServer, openApp, Refused, settle, where } from "../lib/fakeServer.testutil";
import AttentionButton from "./AttentionButton";

// The round button that floats over every page: it shows how many messages are
// unread, and a tap opens the chat that waits longest.

const unread = (id, count, hour) => ({ id, unread_count: count, last_message_at: `2026-01-01T${hour}:00:00Z` });

let server, list;
beforeEach(() => {
  browser();
  vi.spyOn(console, "error").mockImplementation(() => {}); // the page tells the console that it is offline
  list = [unread("old", 2, "08"), unread("new", 1, "09")];
  server = fakeServer({ "GET /api/agents/unread-list": () => ({ agents: list }) });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = (path = "/projects") => openApp({ "/projects": <AttentionButton />, "/split": <AttentionButton /> }, path);
const update = (id, count, hour) => server.push("agent_update", { agent_id: id, status: "IDLE", ...unread(id, count, hour) });
/** Finger or mouse down, perhaps a way to go, and up again after `ms`. */
const press = async (element, { ms = 0, by = 0 } = {}) => {
  await act(async () => fireEvent.mouseDown(element, { button: 0, clientX: 10, clientY: 10 }));
  if (by) fireEvent.mouseMove(window, { clientX: 10 + by, clientY: 10 });
  await settle(ms);
  await act(async () => fireEvent.mouseUp(window));
  await settle();
};
const fab = () => document.querySelector("button.rounded-full");

describe("the button with the number of unread messages", () => {
  it("counts messages, not chats, and opens the chat that waits longest", async () => {
    await open();
    await press(button("3"));
    expect(where()).toBe("/agents/old");
  });

  it("follows what the server says about each chat", async () => {
    await open();
    await update("new", 4, "10");
    expect(fab()).toHaveTextContent("6");
    await update("old", 0, "08");
    expect(fab()).toHaveTextContent("4");
    await update("new", 100, "11");
    expect(fab()).toHaveTextContent("99+");
    // news about an agent that say nothing about messages
    await server.push("agent_update", { agent_id: "new", status: "EXECUTING" });
    expect(fab()).toHaveTextContent("99+");
  });

  it("opens the split screen when nothing is unread, and isn't shown there", async () => {
    list = [];
    await open();
    expect(fab()).toHaveTextContent("");
    await press(fab());
    expect(where()).toBe("/split");
    expect(fab()).toBeNull();
  });

  it("opens the split screen after a long press, whatever is unread", async () => {
    await open();
    await press(button("3"), { ms: 700 });
    expect(where()).toBe("/split");
  });

  it("opens nothing when it is only moved, and stays where it was put", async () => {
    const at = { left: 300, top: 200, right: 344, bottom: 244, width: 44, height: 44 }; // jsdom has no layout
    const view = await open();
    const before = fab().style.right;
    vi.spyOn(fab(), "getBoundingClientRect").mockReturnValue(at);
    await press(button("3"), { by: -60, ms: 700 });
    expect(where()).toBe("/projects");
    const { right, bottom } = fab().style;
    expect(right).not.toBe(before);
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(at);
    view.unmount();
    await open();
    expect([fab().style.right, fab().style.bottom]).toEqual([right, bottom]);
  });

  it("catches up on what it missed while the connection was gone", async () => {
    await open();
    server.offline = true;
    await act(async () => server.sockets.at(-1).close());
    list = [unread("old", 7, "08")];
    await settle(5000);
    expect(fab()).toHaveTextContent("3");
    server.offline = false;
    await settle(60000);
    expect(fab()).toHaveTextContent("7");
  });

  it("keeps the number when the server can't be asked", async () => {
    await open();
    server.routes["GET /api/agents/unread-list"] = () => { throw new Refused(503, "database is locked"); };
    await act(async () => window.dispatchEvent(new CustomEvent("agents-data-changed")));
    await settle();
    expect(fab()).toHaveTextContent("3");
  });
});
