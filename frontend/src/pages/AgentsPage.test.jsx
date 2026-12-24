import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, within } from "@testing-library/react";
import { browser, button, buttons, fakeServer, longPress, openApp, Refused, settle, tap, type, where, writes } from "../lib/fakeServer.testutil";
import { POLL_INTERVAL } from "../lib/constants";
import { agentBriefCache } from "../lib/detailCache";
import AgentsPage from "./AgentsPage";

const agent = (id, extra) => ({
  id, name: `Agent ${id}`, project: "demo", status: "IDLE", unread_count: 0, last_message_preview: `words of ${id}`,
  created_at: "2026-01-01T10:00:00Z", ...extra,
});

let server, agents;
beforeEach(() => {
  browser();
  agents = [agent("a1", { last_message_at: "2026-01-03T10:00:00Z" }), agent("a2", { last_message_at: "2026-01-04T10:00:00Z" }),
    agent("a3", { status: "STOPPED", last_message_at: "2026-01-02T10:00:00Z" })];
  const change = (id, data) => { agents = agents.map((a) => (a.id === id ? { ...a, ...data } : a)); return {}; };
  server = fakeServer({
    "GET /api/agents": () => agents,
    "PUT /api/agents/:id/read": ({ params }) => change(params.id, { unread_count: 0 }),
    "DELETE /api/agents/:id": ({ params }) => change(params.id, { status: "STOPPED" }),
    "DELETE /api/agents/:id/permanent": ({ params }) => { agents = agents.filter((a) => a.id !== params.id); },
    "GET /api/messages/search": { total: 0, results: [] },
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = () => openApp({ "/agents": <AgentsPage theme="dark" onToggleTheme={() => {}} />, "/agents/:id": <p>the chat</p> }, "/agents");
const names = () => [...document.querySelectorAll("[data-agent-id] h3")].map((h) => h.textContent);
const row = (id) => document.querySelector(`[data-agent-id=${id}]`);

describe("the list", () => {
  it("has the starred agents first and then the newest words first", async () => {
    agents[2].starred = true;
    await open();
    expect(names()).toEqual(["Agent a3", "Agent a2", "Agent a1"]);
  });

  it.each([
    ["All5", ["a1", "a2", "a3", "a4", "a5"]],
    ["Active4", ["a1", "a2", "a4", "a5"]],
    ["Lessons2", ["a4", "a5"]],
    ["Stopped1", ["a3"]],
  ])("shows under the tab %s what its number counts", async (tab, ids) => {
    agents.push(agent("a4", { has_pending_suggestions: true }), agent("a5", { insight_status: "failed" }));
    await open();
    await tap(button(tab));
    expect(names().sort()).toEqual(ids.map((id) => `Agent ${id}`));
  });

  it("keeps the agents that are set aside apart under Active", async () => {
    agents[0].deferred_to = "2030-01-01T10:00:00Z";
    await open();
    expect(names()).toContain("Agent a1");
    await tap(button("Active2"));
    expect(names()).toEqual(["Agent a2"]);
    await tap(button("Set aside (1)"));
    expect(names()).toEqual(["Agent a2", "Agent a1"]);
  });

  it("opens the chat of the agent that is tapped", async () => {
    await open();
    await tap(row("a1"));
    expect(where()).toBe("/agents/a1");
  });

  it("says so when the server can't be reached, and loads after Retry", async () => {
    server.routes["GET /api/agents"] = () => { throw new Refused(500, "database is locked"); };
    await open();
    expect(screen.getByText("Couldn't load the chats: database is locked")).toBeInTheDocument();
    expect(screen.queryByText("No chats yet")).toBeNull();
    expect(screen.getByText("All")).toHaveTextContent(/^All$/); // not "All 0"
    server.routes["GET /api/agents"] = () => agents;
    await tap(button("Retry"));
    expect(names()).toHaveLength(3);
    expect(screen.getByText("All")).toHaveTextContent("All3");
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("comes by itself when the server is back", async () => {
    server.routes["GET /api/agents"] = () => { throw new Refused(500, "database is locked"); };
    await open();
    server.routes["GET /api/agents"] = () => agents;
    await settle(POLL_INTERVAL);
    expect(names()).toHaveLength(3);
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("keeps what it shows while the server is away", async () => {
    await open();
    vi.spyOn(console, "error").mockImplementation(() => {});
    server.offline = true;
    await settle(2 * POLL_INTERVAL);
    expect(names()).toHaveLength(3);
  });
});

describe("news from the server", () => {
  it("shows a new agent, its state and its unread messages without a new request", async () => {
    await open();
    const before = server.requests.length;
    await server.push("agent_created", agent("a9", { last_message_at: "2026-02-01T10:00:00Z" }));
    await server.push("agent_update", { agent_id: "a9", status: "EXECUTING", unread_count: 3, last_message_preview: "done", name: "Parser" });
    expect(names()[0]).toBe("Parser");
    expect(row("a9")).toHaveTextContent("done");
    expect(within(row("a9")).getByText("3")).toBeInTheDocument();
    expect(server.requests).toHaveLength(before);
  });

  it("doesn't list the subagents of an agent", async () => {
    await open();
    await server.push("agent_update", { agent_id: "sub1", status: "EXECUTING", is_subagent: true });
    expect(names()).toHaveLength(3);
  });

  it("shows a new agent of which it hears only by an update", async () => {
    await open();
    agents.push(agent("a9", { project: "other" }));
    await server.push("agent_update", { agent_id: "a9", status: "EXECUTING", project: "other", name: "Agent a9" });
    await settle();
    expect(row("a9")).toHaveTextContent("other");
    expect(names()).toHaveLength(4);
  });

  it.each([["the poll", true], ["the first request", false]])("shows the newer state when the answer to %s comes late", async (_, opened) => {
    if (opened) await open();
    let answer;
    const old = structuredClone(agents);
    server.routes["GET /api/agents"] = () => new Promise((resolve) => { answer = () => resolve(old); });
    if (opened) await settle(POLL_INTERVAL);
    else await open();
    const late = answer;
    agents[0] = { ...agents[0], status: "EXECUTING" };
    server.routes["GET /api/agents"] = () => new Promise(() => {}); // and no later answer puts it right
    await server.push("agent_update", { agent_id: "a1", status: "EXECUTING" });
    await act(async () => late());
    await settle();
    expect(agentBriefCache.get("a1").status).toBe("EXECUTING");
    await tap(button("Active2"));
    expect(row("a1").querySelector(".animate-glow")).not.toBeNull();
  });

  it("shows a star that another device sets", async () => {
    await open();
    await server.push("session_star_changed", { agent_id: "a1", starred: true });
    expect(names()[0]).toBe("Agent a1");
  });

  it("drops an agent that was deleted on another device", async () => {
    await open();
    agents = agents.filter((a) => a.id !== "a2");
    await settle(POLL_INTERVAL);
    expect(names()).toEqual(["Agent a1", "Agent a3"]);
  });

  it("keeps an agent that was created while the list was on its way", async () => {
    await open();
    let answer;
    server.routes["GET /api/agents"] = () => new Promise((resolve) => { answer = resolve; });
    await settle(POLL_INTERVAL);
    await server.push("agent_created", agent("a9"));
    await act(async () => answer(agents)); // as it was before a9
    await settle();
    expect(names()).toContain("Agent a9");
  });
});

describe("search", () => {
  it("finds agents by name, project and last words, and messages on the server", async () => {
    agents[0].name = "Parser";
    agents[1].project = "parser-lib";
    server.routes["GET /api/messages/search"] = ({ query }) => ({
      total: 4,
      results: ["m1", "m2", "m3", "m4"].map((id) => ({ message_id: id, agent_id: "a3", agent_name: "Agent a3", project: "demo", content_snippet: `${query.q} in ${id}`, created_at: "2026-01-01T10:00:00Z" })),
    });
    await open();
    await type(screen.getByPlaceholderText("Search chats"), "pars");
    expect(names().sort()).toEqual(["Agent a2", "Parser"]);
    await settle(300);
    expect(screen.getByText("4 messages found")).toBeInTheDocument();
    expect(screen.getByText("+1 more")).toBeInTheDocument();
    await tap(screen.getByText("pars in m2"));
    expect(where()).toBe("/agents/a3?focus=m2&q=pars");
  });

  it("asks the server once per word and not per letter", async () => {
    await open();
    const field = screen.getByPlaceholderText("Search chats");
    for (const text of ["pa", "par", "pars"]) await type(field, text);
    await settle(300);
    expect(server.asked("GET /api/messages/search").map((r) => r.query.q)).toEqual(["pars"]);
    expect(screen.getByText('No messages match "pars"')).toBeInTheDocument();
  });

  it("says that the messages couldn't be searched, until the next search works", async () => {
    const working = server.routes["GET /api/messages/search"];
    server.routes["GET /api/messages/search"] = () => { throw new Refused(500, "Database is locked"); };
    await open();
    const field = screen.getByPlaceholderText("Search chats");
    await type(field, "pars");
    await settle(300);
    expect(screen.getByText("Couldn't search the messages: Database is locked")).toBeInTheDocument();
    server.routes["GET /api/messages/search"] = working;
    await type(field, "parse");
    await settle(300);
    expect(screen.queryByText(/Couldn't search/)).toBeNull();
    expect(screen.getByText('No messages match "parse"')).toBeInTheDocument();
  });
});

describe("several agents at once", () => {
  const select = async (...ids) => {
    await longPress(row(ids[0]));
    for (const id of ids.slice(1)) await tap(row(id));
  };

  it("selects with a long press, and a tap no longer opens the chat", async () => {
    await open();
    await select("a1", "a2");
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    await tap(row("a1"));
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    expect(where()).toBe("/agents");
    await tap(button("Done"));
    await tap(row("a1"));
    expect(where()).toBe("/agents/a1");
  });

  it("stops only those that run, and only of the selected ones", async () => {
    await open();
    await select("a1", "a3");
    await tap(button("Stop 1"));
    expect(writes(server)).toEqual(["DELETE /api/agents/a1"]);
    expect(screen.getByText("Stopped 1 chat")).toBeInTheDocument();
    expect(button("Stopped2")).toBeInTheDocument();
  });

  it("deletes only stopped ones, after a question", async () => {
    await open();
    await select("a1", "a3");
    confirm.mockReturnValueOnce(false);
    await tap(button("Delete 1"));
    expect(writes(server)).toEqual([]);
    await tap(button("Delete 1"));
    expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining("Permanently delete 1 chat "));
    expect(writes(server)).toEqual(["DELETE /api/agents/a3/permanent"]);
    expect(names()).toEqual(["Agent a2", "Agent a1"]);
  });

  it("marks as read what has something unread, and goes on after a failure", async () => {
    for (const a of agents) a.unread_count = 1;
    agents[1].unread_count = 0;
    const read = server.routes["PUT /api/agents/:id/read"];
    server.routes["PUT /api/agents/:id/read"] = (request) => {
      if (request.params.id === "a1") throw new Refused(500, "no");
      return read(request);
    };
    await open();
    await select("a1", "a2", "a3");
    await tap(button("Read 2"));
    expect(screen.getByText("Marked 1 read, failed 1")).toBeInTheDocument();
    expect(agents.map((a) => a.unread_count)).toEqual([1, 0, 0]);
  });

  it("leaves alone a selected agent that the search has hidden", async () => {
    await open();
    await select("a1", "a2");
    await type(screen.getByPlaceholderText("Search chats"), "words of a2");
    await tap(button("Stop 1"));
    expect(writes(server)).toEqual(["DELETE /api/agents/a2"]);
  });
});

describe("a star that is taken away", () => {
  const star = () => screen.queryByTitle("Unstar") || screen.queryByTitle("Re-star");
  beforeEach(() => {
    Object.assign(agents[0], { starred: true, session_id: "s1" });
    server.routes["DELETE /api/projects/:project/sessions/:session/star"] = {};
  });

  it("can be put back until the page is left", async () => {
    await open();
    await tap(star());
    expect(names()[0]).toBe("Agent a1");
    await tap(star());
    await tap(row("a2"));
    expect(writes(server)).toEqual([]);
  });

  it("goes to the server when the page is left", async () => {
    await open();
    await tap(star());
    expect(writes(server)).toEqual([]);
    await tap(row("a2"));
    expect(writes(server)).toEqual(["DELETE /api/projects/demo/sessions/s1/star"]);
  });
});

describe("sessions that were found on the computer", () => {
  const inTmux = { file: "k1.json", session_id: "s1", tmux_session: "work", tmux_pane: "%3", project_name: "demo" };
  const outside = { file: "k2.json", session_id: "s2", project_name: "demo", rejected: true, reason: "missing_tmux_pane" };
  let sessions;
  beforeEach(() => {
    sessions = [inTmux, outside];
    server.routes["GET /api/unlinked-sessions"] = () => sessions;
    for (const verb of ["adopt", "drop", "convert-and-adopt"]) {
      server.routes[`POST /api/unlinked-sessions/:key/${verb}`] = ({ params }) => {
        sessions = sessions.filter((s) => s.file !== `${params.key}.json`);
        return {};
      };
    }
  });

  it("adopts one into its project", async () => {
    await open();
    await tap(button("Add"));
    expect(server.asked("POST /api/unlinked-sessions/k1/adopt")[0].body).toEqual({ project: "demo" });
    expect(button(/1 session in your terminal/)).toBeInTheDocument();
    expect(buttons("Add")).toEqual([]);
  });

  it("says why adopting failed and keeps the session", async () => {
    server.routes["POST /api/unlinked-sessions/:key/adopt"] = () => { throw new Refused(409, "pane is gone"); };
    await open();
    await tap(button("Add"));
    expect(screen.getByText("pane is gone")).toBeInTheDocument();
    expect(button("Add")).toBeEnabled();
  });

  it("ends the program in a terminal only after a question", async () => {
    await open();
    confirm.mockReturnValueOnce(false);
    await tap(button("Move here"));
    expect(writes(server)).toEqual([]);
    await tap(button("Move here"));
    expect(writes(server)).toEqual(["POST /api/unlinked-sessions/k2/convert-and-adopt"]);
  });

  it("brings back a dismissed one if the server refuses", async () => {
    await open();
    const [dismiss] = screen.getAllByTitle(/^Hide it/);
    server.routes["POST /api/unlinked-sessions/:key/drop"] = () => { throw new Refused(500, "disk full"); };
    await tap(dismiss);
    expect(screen.getByText("disk full")).toBeInTheDocument();
    expect(button(/2 sessions in your terminal/)).toBeInTheDocument();
  });
});
