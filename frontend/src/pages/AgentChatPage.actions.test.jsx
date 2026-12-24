import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen } from "@testing-library/react";
import { Link } from "react-router-dom";
import { prefetchChatData } from "../lib/chatPrefetch";
import { POLL_IDLE_INTERVAL } from "../lib/constants";
import { agentBriefCache } from "../lib/detailCache";
import { browser, button, buttons, fakeServer, openApp, Refused, settle, tap, type, where, writes } from "../lib/fakeServer.testutil";
import AgentChatPage from "./AgentChatPage";

// What a user does in a chat besides writing. AgentChatPage.test.jsx has the
// rest: two chats, undelivered and edited messages, voice and the stop dialog.

vi.mock("../lib/voiceStore", async (original) => ({ ...(await original()), getVoiceJob: async () => null, claimVoiceJob: async () => null }));
vi.mock("../components/TerminalOverlay", () => ({ default: ({ agentId }) => <p>terminal of {agentId}</p> }));
vi.setConfig({ testTimeout: 30000 }); // the page is large, and slow to draw on a busy computer

const at = "2026-01-01T10:00:00Z";
const agentSays = (id, content, interactive) => ({
  id, seq: 1, role: "AGENT", kind: "text", status: "COMPLETED", content, created_at: at,
  ...(interactive ? { metadata: { interactive: [interactive] } } : {}),
});
const waiting = (id, content, extra) => ({ id, role: "USER", status: "queued", source: "web", content, created_at: at, ...extra });

let server, agent, sent, queue;
const setAgent = (change) => { agent = { ...agent, ...change }; return agent; };
beforeEach(() => {
  browser();
  agent = {
    id: "a1", name: "Parser", project: "demo", status: "IDLE", cli_sync: true, tmux_pane: "%1", unread_count: 0,
    muted: false, deferred_to: null, session_id: "s1", created_at: at,
  };
  sent = [agentSays("m1", "Which way?")];
  queue = [];
  server = fakeServer({
    "GET /api/agents/a1": () => agent,
    "PUT /api/agents/a1": ({ body }) => setAgent(body),
    "PUT /api/agents/a1/read": () => { setAgent({ unread_count: 0 }); },
    "GET /api/agents/a1/display/sent": ({ query }) => ({ messages: query.offset ? [] : sent, next_offset: 1000, has_earlier: false, has_later: false }),
    "GET /api/agents/a1/display/pre-sent": () => ({ entries: queue }),
    "GET /api/projects/demo/bookmarks": [],
    "GET /api/projects/demo/sessions": [{ session_id: "s1", starred: false }],
    "GET /api/projects/demo/file": { exists: false },
    "PUT /api/projects/demo/sessions/s1/star": {},
    "POST /api/agents/a1/answer": {},
    "POST /api/agents/a1/escape": {},
    "POST /api/agents/a1/permission/:request/respond": {},
    "PUT /api/agents/a1/messages/:id": ({ params, body }) => {
      queue = queue.map((m) => (m.id === params.id ? { ...m, ...body, scheduled_at: null, status: "queued" } : m));
      return queue.find((m) => m.id === params.id);
    },
    "DELETE /api/agents/a1/messages/:id": ({ params }) => { queue = queue.filter((m) => m.id !== params.id); },
  });
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => { delete document.visibilityState; vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = async () => {
  const view = await openApp({ "/agents/:id": <AgentChatPage theme="dark" onToggleTheme={() => {}} />, "/agents": <p>the list</p> }, "/agents/a1");
  await settle(100);
  return view;
};
const composer = () => document.querySelector(".glass-bar-nav textarea");
const refuse = (route, why = "tmux is gone") => { server.routes[route] = () => { throw new Refused(500, why); }; };
const option = (label) => buttons(new RegExp(`^${label}`))[0];

describe("the input field", () => {
  beforeEach(() => { server.routes["POST /api/agents/a1/messages"] = ({ body }) => { queue.push(waiting("q1", body.content)); return queue[0]; }; });

  it("sends with Enter, but not with Shift+Enter, and shows the message in the queue", async () => {
    await open();
    await type(composer(), "go left");
    await act(async () => fireEvent.keyDown(composer(), { key: "Enter", shiftKey: true }));
    expect(writes(server)).toEqual([]);
    await act(async () => fireEvent.keyDown(composer(), { key: "Enter" }));
    await settle(100);
    expect(server.asked("POST /api/agents/a1/messages").map((r) => r.body.content)).toEqual(["go left"]);
    expect(composer()).toHaveValue("");
    expect(screen.getAllByText("go left")).toHaveLength(1);
  });

  it("doesn't send blanks", async () => {
    await open();
    await type(composer(), "  \n ");
    await act(async () => fireEvent.keyDown(composer(), { key: "Enter" }));
    expect(writes(server)).toEqual([]);
  });

  it("is closed while the agent is stopped", async () => {
    setAgent({ status: "STOPPED" });
    await open();
    expect(composer()).toBeDisabled();
    expect(button("Resume")).toBeEnabled();
  });
});

describe("a message for later", () => {
  beforeEach(() => { queue = [waiting("q1", "water the plants", { status: "scheduled", scheduled_at: "2030-01-01T10:00:00Z" })]; });
  const menu = () => act(async () => fireEvent.doubleClick(screen.getByText("water the plants").closest(".rounded-2xl")));

  it("can be sent now", async () => {
    await open();
    await menu();
    await tap(buttons(/send now/i)[0]);
    expect(server.asked("PUT /api/agents/a1/messages/q1")[0].body).toEqual({ scheduled_at: "" });
    expect(screen.getByText("Sending now")).toBeInTheDocument();
  });

  it("stays where it is if it can't be deleted", async () => {
    refuse("DELETE /api/agents/a1/messages/:id", "database is locked");
    await open();
    await menu();
    await tap(button("Delete"));
    expect(screen.getByText("Couldn't delete it: database is locked")).toBeInTheDocument();
    expect(screen.getByText("water the plants")).toBeInTheDocument();
  });
});

describe("a question of the agent", () => {
  const questions = [
    { question: "Which way?", options: [{ label: "Left" }, { label: "Right" }] },
    { question: "How fast?", options: [{ label: "Slow" }, { label: "Quick" }] },
  ];
  const ask = (extra) => { sent = [agentSays("m1", "I have to ask.", { type: "ask_user_question", tool_use_id: "t1", questions, answer: null, ...extra })]; };

  it("is answered one after the other", async () => {
    ask();
    await open();
    expect(option("Quick")).toBeDisabled();
    await tap(option("Right"));
    await tap(option("Slow"));
    expect(server.asked("POST /api/agents/a1/answer").map((r) => r.body)).toEqual([
      { tool_use_id: "t1", type: "ask_user_question", selected_index: 1, question_index: 0 },
      { tool_use_id: "t1", type: "ask_user_question", selected_index: 0, question_index: 1 },
    ]);
    expect(option("Left")).toBeDisabled();
  });

  it("can be answered again if the answer didn't arrive", async () => {
    ask();
    refuse("POST /api/agents/a1/answer");
    await open();
    await tap(option("Left"));
    expect(screen.getByText("Couldn't send the answer: tmux is gone")).toBeInTheDocument();
    expect(option("Left")).toBeEnabled();
  });

  it("can still be answered if only that of the next question arrived, also with the same options", async () => {
    const options = [{ label: "Yes" }, { label: "No" }];
    ask({
      questions: [{ question: "Run the tests?", options }, { question: "Push after?", options }],
      selected_indices: { 1: 0 }, answer: '"Push after?"="Yes"',
    });
    await open();
    await tap(buttons(/^No/)[0]);
    expect(server.asked("POST /api/agents/a1/answer").map((r) => r.body)).toEqual([
      { tool_use_id: "t1", type: "ask_user_question", selected_index: 1, question_index: 0 },
    ]);
  });

  it.each([
    ["the answers of the server", { selected_indices: { 0: 1, 1: 0 } }],
    ["the text of the answer", { answer: 'User answered: "Which way?"="Right", "How fast?"="Slow"' }],
    ["a dismissal", { answer: "User declined to answer questions" }],
  ])("can't be answered twice, says %s", async (what, extra) => {
    ask(extra);
    await open();
    for (const label of ["Left", "Right", "Slow", "Quick"]) expect(option(label)).toBeDisabled();
  });
});

describe("a request for permission", () => {
  const ask = (extra) => { sent = [agentSays("m1", "May I?", { type: "permission_prompt", tool_use_id: "t1", tool_name: "Bash", questions: [{ question: "Run make?" }], answer: null, ...extra })]; };

  it.each([["Yes", "allow"], ["Yes, and always allow", "allow_always"], ["No", "deny"]])("%s is sent as %s", async (label, decision) => {
    ask({ request_id: "r1" });
    await open();
    await tap(buttons(new RegExp(`^${label}(Just|Don't)`))[0]);
    expect(server.asked("POST /api/agents/a1/permission/r1/respond").map((r) => r.body)).toEqual([{ decision, tool_name: "Bash" }]);
    expect(screen.getByText(decision === "deny" ? "Denied" : "Allowed")).toBeInTheDocument();
  });

  it("looks unanswered if the answer didn't arrive", async () => {
    ask({ request_id: "r1" });
    refuse("POST /api/agents/a1/permission/:request/respond", "Request expired");
    await open();
    await tap(option("Yes"));
    expect(screen.getByText("Couldn't send the answer: Request expired")).toBeInTheDocument();
    expect(screen.queryByText("Allowed")).toBeNull();
    expect(option("Yes")).toBeEnabled();
  });
});

describe("a plan", () => {
  const plan = (extra) => { sent = [agentSays("m1", "My plan.", { type: "exit_plan_mode", tool_use_id: "t1", plan: "# Steps", answer: null, ...extra })]; };

  it("is shown and answered", async () => {
    plan();
    await open();
    expect(screen.getByText("Steps")).toBeInTheDocument();
    await tap(option("Yes, manual approval"));
    expect(server.asked("POST /api/agents/a1/answer")[0].body).toEqual({ tool_use_id: "t1", type: "exit_plan_mode", selected_index: 1 });
    expect(option("Yes, bypass")).toBeDisabled();
  });

  it.each([
    ["User declined the plan", "Skipped"], ["Yes, bypass permissions", "Answered"],
    // In the terminal. Words of the plan were taken for the choice, or the card looked open.
    ["User has approved your plan.\n\n1. Write the manual", "Answered"],
  ])("answered with %s says %s", async (answer, badge) => {
    plan({ answer });
    await open();
    expect(screen.getByText(badge)).toBeInTheDocument();
    expect(option("Give feedback")).toBeDisabled();
  });
});

describe("the head of the chat", () => {
  const LATER = "2030-05-01T10:00:00Z";

  it("sets the agent aside, and brings it back", async () => {
    await open();
    await tap(button("Set aside"));
    await tap(button(/^Tomorrow/));
    expect(new Date(agent.deferred_to).getTime()).toBeGreaterThan(Date.now());
    await tap(button(/^Set aside until/));
    await tap(button(/^Clear|^Remove/));
    expect(agent.deferred_to).toBeNull();
    expect(button("Set aside")).toBeInTheDocument();
  });

  it("still shows until when the agent is set aside if another time couldn't be saved", async () => {
    setAgent({ deferred_to: LATER });
    await open();
    const before = button(/^Set aside until/).title;
    refuse("PUT /api/agents/a1", "database is locked");
    await tap(button(/^Set aside until/));
    await tap(button(/^Tomorrow/));
    expect(screen.getByText("Couldn't set it aside: database is locked")).toBeInTheDocument();
    expect(button(/^Set aside until/).title).toBe(before);
  });

  it("mutes the agent, and says so only if the server knows", async () => {
    await open();
    await tap(button("Mute notifications"));
    expect(agent.muted).toBe(true);
    expect(screen.getByText("Chat muted")).toBeInTheDocument();
    refuse("PUT /api/agents/a1", "database is locked");
    await tap(button("Unmute notifications"));
    expect(screen.getByText("Couldn't mute or unmute: database is locked")).toBeInTheDocument();
    expect(screen.queryByText("Chat unmuted")).toBeNull();
    expect(button("Unmute notifications")).toBeInTheDocument();
  });

  it("takes the star away again if it couldn't be saved", async () => {
    await open();
    await tap(button("Star"));
    expect(button("Unstar")).toBeInTheDocument();
    refuse("DELETE /api/projects/demo/sessions/s1/star", "no");
    await tap(button("Unstar"));
    expect(screen.getByText("Couldn't change the star: no")).toBeInTheDocument();
    expect(button("Unstar")).toBeInTheDocument();
  });

  it("keeps a new name in its field if it couldn't be saved", async () => {
    refuse("PUT /api/agents/a1", "database is locked");
    await open();
    await act(async () => fireEvent.doubleClick(screen.getByTitle("Double-tap to rename")));
    const field = () => document.querySelector("input[maxlength='200']");
    await type(field(), "Parser for the invoices");
    await act(async () => fireEvent.keyDown(field(), { key: "Enter" }));
    await settle();
    expect(screen.getByText("Couldn't rename: database is locked")).toBeInTheDocument();
    expect(field()).toHaveValue("Parser for the invoices");
  });

  it("opens the terminal of this agent", async () => {
    await open();
    await tap(button("Open its terminal"));
    await vi.waitFor(() => expect(screen.getByText("terminal of a1")).toBeInTheDocument());
  });

  it("says that the agent is gone, and leads back to the list", async () => {
    server.routes["GET /api/agents/a1"] = () => { throw new Refused(404, "Agent not found"); };
    await open();
    expect(screen.getByText("Chat not found")).toBeInTheDocument();
    await tap(button("Back to Chats"));
    expect(where()).toBe("/agents");
  });
});

describe("unread messages", () => {
  const look = (state) => act(async () => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    document.dispatchEvent(new Event("visibilitychange"));
  });

  it("are read when the chat is open", async () => {
    setAgent({ unread_count: 2 });
    await open();
    expect(writes(server)).toEqual(["PUT /api/agents/a1/read"]);
  });

  it("stay unread while the chat is open in a tab that nobody sees", async () => {
    await open();
    await look("hidden");
    setAgent({ unread_count: 1 });
    await server.push("agent_update", { agent_id: "a1", status: "IDLE", unread_count: 1 });
    await settle(1000);
    expect(writes(server)).toEqual([]);
    await look("visible");
    await settle();
    expect(writes(server)).toEqual(["PUT /api/agents/a1/read"]);
  });
});

describe("the lessons of a stopped agent", () => {
  beforeEach(() => {
    setAgent({ status: "STOPPED", has_pending_suggestions: true });
    server.routes["GET /api/agents/a1/suggestions"] = [{ id: "l1", content: "Half the salt is enough" }];
  });

  it("are still there, and the page says why, if they couldn't be kept or discarded", async () => {
    refuse("POST /api/agents/a1/apply-suggestions", "The disk is full.");
    refuse("DELETE /api/agents/a1/suggestions", "The disk is full.");
    await open();
    await tap(button("Keep 1"));
    expect(screen.getByText("Couldn't keep the lessons: The disk is full.")).toBeInTheDocument();
    await tap(button("Discard all"));
    expect(screen.getByText("Couldn't discard the lessons: The disk is full.")).toBeInTheDocument();
    expect(screen.getByText("Half the salt is enough")).toBeInTheDocument();
    expect(button("Keep 1")).toBeEnabled();
  });

  it("can't be written down again, and the page says why", async () => {
    setAgent({ has_pending_suggestions: false, insight_status: "failed" });
    refuse("POST /api/agents/a1/regenerate-insights", "The disk is full.");
    await open();
    await tap(button("Retry"));
    expect(screen.getByText("Couldn't retry: The disk is full.")).toBeInTheDocument();
    expect(button("Retry")).toBeEnabled();
  });

  it.each([
    ["that wait for an answer", true, "Half the salt is enough"],
    ["that were kept", false, "1 lesson saved"],
  ])("can be loaded again if those %s couldn't be loaded", async (_, waiting, shown) => {
    setAgent({ has_pending_suggestions: waiting });
    refuse("GET /api/agents/a1/suggestions", "Database is locked");
    await open();
    expect(screen.getByText("Couldn't load the lessons: Database is locked")).toBeInTheDocument();
    server.routes["GET /api/agents/a1/suggestions"] = [{ id: "l1", content: "Half the salt is enough", status: "accepted" }];
    await tap(button("Retry"));
    expect(screen.getByText(shown)).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });
});

describe("a chat that can't be loaded", () => {
  const CHAT = ["GET /api/agents/a1", "GET /api/agents/a1/display/sent", "GET /api/agents/a1/display/pre-sent"];
  let working;
  const down = (status = 500, why = "Database is locked") => {
    working = { ...server.routes };
    for (const route of CHAT) server.routes[route] = () => { throw new Refused(status, why); };
  };
  const up = () => { for (const route of CHAT) server.routes[route] = working[route]; };
  const message = "Couldn't load this chat: Database is locked";
  // From the list, which knows the name and the state of the agent already.
  const openFromList = async () => {
    await openApp({ "/agents/:id": <AgentChatPage theme="dark" onToggleTheme={() => {}} />, "/agents": <Link to="/agents/a1">Parser</Link> }, "/agents");
    agentBriefCache.set("a1", agent);
    await tap(screen.getByText("Parser"));
    await settle(100);
  };

  it("isn't gone, and comes with Retry", async () => {
    down();
    await open();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.queryByText("Chat not found")).toBeNull();
    await tap(button("Retry"));
    expect(screen.getByText(message)).toBeInTheDocument();
    up();
    await tap(button("Retry"));
    expect(screen.getByText("Which way?")).toBeInTheDocument();
    expect(screen.queryByText(message)).toBeNull();
  });

  it("comes by itself when the server is back, with its lessons", async () => {
    setAgent({ status: "STOPPED" });
    server.routes["GET /api/agents/a1/suggestions"] = [{ id: "l1", content: "Half the salt is enough", status: "accepted" }];
    down();
    await open();
    await settle(POLL_IDLE_INTERVAL);
    expect(screen.getByText(message)).toBeInTheDocument();
    up();
    await settle(POLL_IDLE_INTERVAL);
    expect(screen.getByText("Which way?")).toBeInTheDocument();
    expect(screen.getByText("1 lesson saved")).toBeInTheDocument();
  });

  it("says so instead of the messages if the list knew the agent", async () => {
    down();
    await openFromList();
    expect(composer()).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.queryByText("This chat is not loaded yet")).toBeNull();
    up();
    await tap(button("Retry"));
    expect(screen.getByText("Which way?")).toBeInTheDocument();
  });

  it("is gone if the server doesn't know the agent any more, also when the list still did", async () => {
    down(404, "Agent not found");
    await openFromList();
    expect(screen.getByText("Chat not found")).toBeInTheDocument();
    expect(composer()).toBeNull();
  });

  it("isn't called gone while the agent is still on its way", async () => {
    server.routes["GET /api/agents/a1"] = () => new Promise(() => {});
    await open();
    expect(screen.queryByText("Chat not found")).toBeNull();
  });

  it("keeps what it shows while the server is away", async () => {
    await open();
    down();
    await settle(2 * POLL_IDLE_INTERVAL);
    expect(screen.getByText("Which way?")).toBeInTheDocument();
    expect(screen.queryByText(message)).toBeNull();
  });

  it("comes with the tap although the request while the mouse was over it failed", async () => {
    down();
    await act(async () => prefetchChatData("a1"));
    up();
    await open();
    expect(screen.getByText("Which way?")).toBeInTheDocument();
  });
});
