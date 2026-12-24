import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useEffect } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";

// The real page with everything it consists of. Only the server, the WebSocket
// and IndexedDB, which jsdom doesn't have, are stand-ins.
vi.mock("../lib/api", async (original) => {
  const actual = await original();
  const stubs = Object.fromEntries(Object.entries(actual).map(
    ([name, value]) => [name, typeof value === "function" ? vi.fn() : value]));
  return { ...stubs, getMediaToken: () => "", subscribeMediaToken: () => () => {} };
});
const voiceJobs = vi.hoisted(() => new Map());
vi.mock("../lib/voiceStore", async (original) => ({
  ...(await original()),
  getVoiceJob: async (key) => voiceJobs.get(key) || null,
  saveVoiceJob: async (key, data) => { voiceJobs.set(key, { key, ...data }); },
  deleteVoiceJob: async (key) => { voiceJobs.delete(key); },
  claimVoiceJob: async (key) => {
    const job = voiceJobs.get(key) || null;
    voiceJobs.delete(key);
    return job;
  },
}));
const socket = vi.hoisted(() => ({
  handlers: new Set(),
  connected: true,
  onOpen: () => () => {},
  sendWsMessage: () => {},
  subscribe(handler) { socket.handlers.add(handler); return () => socket.handlers.delete(handler); },
}));
vi.mock("../contexts/WebSocketContext", () => ({ useWebSocketContext: () => socket }));
vi.mock("../contexts/MonitorContext", () => ({ useMonitor: () => ({}) }));
vi.mock("../hooks/useHealthStatus", () => ({ default: () => ({ status: "ok" }) }));

import * as api from "../lib/api";
import { agentBriefCache } from "../lib/detailCache";
import { ToastProvider } from "../contexts/ToastContext";
import AgentChatPage from "./AgentChatPage";

globalThis.ResizeObserver = globalThis.IntersectionObserver = class {
  observe() {} unobserve() {} disconnect() {}
};
Element.prototype.scrollIntoView = () => {};
window.matchMedia = (media) => ({ matches: false, media, addEventListener() {}, removeEventListener() {} });
globalThis.MediaRecorder = class {
  static isTypeSupported() { return true; }
  state = "inactive";
  mimeType = "audio/webm";
  start() { this.state = "recording"; this.ondataavailable({ data: new Blob([new Uint8Array(5000)]) }); }
  stop() { this.state = "inactive"; setTimeout(() => this.onstop(), 0); }
};
globalThis.AudioContext = class {
  state = "running";
  createMediaStreamSource() { return { connect() {} }; }
  createAnalyser() { return {}; }
  async close() {}
};
Object.defineProperty(navigator, "mediaDevices", {
  configurable: true,
  value: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) },
});

let chats = 0, A, B;
vi.setConfig({ testTimeout: 30000 }); // the page is large, and slow to draw on a busy computer

const now = () => new Date().toISOString();
const agent = (id, extra) => ({
  id, name: id === A ? "Agent A" : "Agent B", project: "p", status: "IDLE", cli_sync: true, tmux_pane: "%1", created_at: now(), ...extra,
});
const said = (id, content, seq = 1) => ({
  id, seq, role: "AGENT", kind: "text", status: "COMPLETED", content, created_at: now(),
});
/** A promise for a server that answers when the test says so. */
function reply() {
  let settle;
  const promise = new Promise((resolve, reject) => { settle = { resolve, reject }; });
  return { promise, ...settle };
}

let server; // what the stand-in answers, per chat
beforeEach(() => {
  chats += 1;
  A = `a${chats}`.padEnd(12, "0");
  B = `b${chats}`.padEnd(12, "0");
  localStorage.clear();
  agentBriefCache.clear();
  voiceJobs.clear();
  socket.handlers.clear();
  server = {
    agents: { [A]: agent(A), [B]: agent(B) },
    sent: { [A]: [said("a1", "hello from A")], [B]: [said("b1", "hello from B")] },
    ends: { [A]: 1000, [B]: 90000 },
    queue: { [A]: [], [B]: [] },
  };
  for (const stub of Object.values(api)) if (vi.isMockFunction(stub)) stub.mockReset().mockResolvedValue({});
  api.fetchAgent.mockImplementation(async (id) => server.agents[id]);
  api.fetchDisplaySent.mockImplementation(async (id, { offset } = {}) => (
    { messages: offset ? [] : server.sent[id], next_offset: server.ends[id], has_earlier: false, has_later: false }));
  api.fetchDisplayPreSent.mockImplementation(async (id) => ({ entries: server.queue[id] }));
  api.fetchProjectBookmarks.mockResolvedValue([]);
  api.fetchProjectSessions.mockResolvedValue([]);
  api.uploadFile.mockImplementation(async (file) => ({ path: `/uploads/${file.name}` }));
});

let navigate;
function Navigator() {
  const go = useNavigate();
  useEffect(() => { navigate = go; }, [go]);
  return null;
}
const settle = (ms = 30) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));
async function open(id) {
  const view = render(
    <MemoryRouter initialEntries={[`/agents/${id}`]}>
      <ToastProvider>
        <Navigator />
        <Routes>
          <Route path="/agents" element={<p>the list</p>} />
          <Route path="/agents/:id" element={<AgentChatPage theme="dark" onToggleTheme={() => {}} />} />
        </Routes>
      </ToastProvider>
    </MemoryRouter>,
  );
  await settle();
  return view;
}
const goTo = async (path) => { await act(async () => navigate(path)); await settle(); };
const switchTo = (id) => goTo(`/agents/${id}`);
const composer = () => document.querySelector(".glass-bar-nav textarea");
const type = (text) => fireEvent.change(composer(), { target: { value: text } });
const press = async (button) => { await act(async () => fireEvent.click(button)); await settle(); };
const send = async (text) => {
  type(text);
  await act(async () => fireEvent.keyDown(composer(), { key: "Enter" }));
  await settle();
};
const attach = async (name) => {
  const file = new File(["x"], name, { type: "text/plain" });
  await act(async () => fireEvent.change(document.querySelector(".glass-bar-nav input[type=file]"), { target: { files: [file] } }));
  await settle();
};
const offline = () => Promise.reject(new Error("Failed to fetch"));

describe("a chat that opens in the place of another one", () => {
  it("doesn't show the undelivered message of the other chat", async () => {
    await open(A);
    api.sendMessage.mockImplementationOnce(offline);
    await send("for A only");
    expect(screen.getByText("for A only")).toBeInTheDocument();

    await switchTo(B);
    expect(screen.getByText("hello from B")).toBeInTheDocument();
    expect(screen.queryByText("for A only")).toBeNull();

    await switchTo(A);
    await press(screen.getByText("Retry"));
    const [first, again] = api.sendMessage.mock.calls;
    expect(first).toEqual([A, "for A only", { id: expect.any(String) }]);
    expect(again).toEqual(first);
    expect(screen.queryByText("Retry")).toBeNull();
  });

  it("doesn't take over the open stop dialog", async () => {
    await open(A);
    await press(screen.getByText("Stop"));
    expect(screen.getByText("Stop this agent?")).toBeInTheDocument();
    await switchTo(B);
    expect(screen.queryByText("Stop this agent?")).toBeNull();
  });

  it("doesn't take over messages and the read position from a late answer", async () => {
    await open(A);
    const late = reply();
    api.fetchDisplaySent.mockImplementationOnce(() => late.promise);
    await send("hi A"); // refreshes the chat
    await switchTo(B);
    late.resolve({ messages: [said("a2", "late words of A", 2)], next_offset: 1200 });
    await settle();
    expect(screen.queryByText("late words of A")).toBeNull();
    await send("hi B");
    expect(api.fetchDisplaySent).toHaveBeenLastCalledWith(B, { offset: 90000 });
  });

  it("doesn't take over the name and status from a late answer", async () => {
    await open(A);
    const late = reply();
    api.fetchAgent.mockImplementationOnce(() => late.promise);
    await send("hi A");
    await switchTo(B);
    late.resolve(agent(A, { status: "EXECUTING" }));
    await settle();
    expect(screen.getByRole("heading")).toHaveTextContent("Agent B");
  });

  it("shows its own name at once and nothing of the other chat while it loads", async () => {
    agentBriefCache.set(B, agent(B));
    await open(A);
    api.fetchDisplaySent.mockImplementation(() => new Promise(() => {}));
    api.fetchAgent.mockImplementation(() => new Promise(() => {}));
    await switchTo(B);
    expect(screen.getByRole("heading")).toHaveTextContent("Agent B");
    expect(screen.queryByText("hello from A")).toBeNull();
  });

  it("has its own draft and attachments, and gives the other chat back its own", async () => {
    await open(A);
    type("half a sentence for A");
    await attach("a.txt");
    await switchTo(B);
    expect(composer()).toHaveValue("");
    expect(screen.queryByText("a.txt")).toBeNull();
    type("and one for B");
    await switchTo(A);
    expect(composer()).toHaveValue("half a sentence for A");
    expect(screen.getByText("a.txt")).toBeInTheDocument();
    await switchTo(B);
    expect(composer()).toHaveValue("and one for B");
  });

  it("gives the other chat back its scroll position, also when it was left while scrolling", async () => {
    await open(A);
    const list = () => document.querySelector("[data-chat-container]");
    list().scrollTop = 321;
    fireEvent.scroll(list());
    await switchTo(B);
    await switchTo(A);
    expect(list().scrollTop).toBe(321);
  });

  it("gets the page back from the other chat's open keyboard", async () => {
    const viewport = Object.assign(new EventTarget(), { height: 800, offsetTop: 0 });
    vi.stubGlobal("visualViewport", viewport);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(800);
    await open(A);
    viewport.height = 400;
    act(() => viewport.dispatchEvent(new Event("resize")));
    expect(document.body.style.position).toBe("fixed");
    await switchTo(B);
    viewport.height = 800;
    act(() => viewport.dispatchEvent(new Event("resize")));
    expect(document.body.style.position).toBe("");
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("doesn't get what was spoken in the other chat", async () => {
    await open(A);
    const transcript = reply();
    api.transcribeVoice.mockImplementation(() => transcript.promise);
    api.refineVoiceText.mockImplementation(async (text) => ({ text }));
    await press(screen.getByTitle("Start voice input"));
    await press(screen.getByTitle("Stop recording"));
    await switchTo(B);
    transcript.resolve({ text: "delete the old checkpoints" });
    await settle();
    expect(composer()).toHaveValue("");
    await switchTo(A);
    expect(composer()).toHaveValue("delete the old checkpoints");
    expect(api.transcribeVoice).toHaveBeenCalledTimes(1);
  });

  it("ends a recording that still runs, and its words wait in the chat they are for", async () => {
    await open(A);
    api.transcribeVoice.mockResolvedValue({ text: "delete the old checkpoints" });
    api.refineVoiceText.mockImplementation(async (text) => ({ text }));
    await press(screen.getByTitle("Start voice input"));
    await switchTo(B);
    expect(screen.queryByTitle("Stop recording")).toBeNull();
    expect(composer()).toHaveValue("");
    await switchTo(A);
    expect(composer()).toHaveValue("delete the old checkpoints");
  });

  it("keeps the note of the stop dialog for its own chat, without what is still being recorded", async () => {
    server.agents[A] = agent(A, { task_id: "t1" });
    await open(A);
    api.transcribeVoice.mockResolvedValue({ text: "take the other road" });
    api.refineVoiceText.mockImplementation(async (text) => ({ text }));
    const note = async () => {
      await press(screen.getByText("Stop"));
      await press(screen.getByText("Redo"));
      return screen.getByPlaceholderText(/What should it do differently/);
    };
    await note();
    await press(screen.getAllByTitle("Start voice input").at(-1));
    await press(screen.getByTitle("Stop recording"));
    expect(screen.getByPlaceholderText(/What should it do differently/)).toHaveValue("take the other road");
    await press(screen.getAllByTitle("Start voice input").at(-1));
    server.agents[B] = agent(B, { task_id: "t2" });
    await switchTo(B);
    expect(await note()).toHaveValue("");
    await switchTo(A);
    expect(await note()).toHaveValue("take the other road");
    expect(composer()).toHaveValue("");
    await press(screen.getByText("Cancel"));
    expect(await note()).toHaveValue("");
  });
});

describe("an undelivered message", () => {
  it("is still there after the chat was left", async () => {
    await open(A);
    api.sendMessage.mockImplementationOnce(offline);
    await send("ten minutes of typing");
    await goTo("/agents");
    await switchTo(A);
    expect(screen.getByText("ten minutes of typing")).toBeInTheDocument();
    await press(screen.getByText("Dismiss"));
    await goTo("/agents");
    await switchTo(A);
    expect(screen.queryByText("ten minutes of typing")).toBeNull();
  });

  it("is shown also if the request fails after the chat was left", async () => {
    await open(A);
    const request = reply();
    api.sendMessage.mockImplementationOnce(() => request.promise);
    await send("ten minutes of typing");
    await goTo("/agents");
    request.reject(new Error("Failed to fetch"));
    await settle();
    await switchTo(A);
    expect(screen.getByText("ten minutes of typing")).toBeInTheDocument();
  });

  it("is not shown if the server has it and only its answer was lost", async () => {
    await open(A);
    api.sendMessage.mockImplementationOnce(async (agentId, content, { id }) => {
      server.queue[A] = [{ id, role: "USER", status: "queued", source: "web", content, created_at: now() }];
      throw new Error("Failed to fetch");
    });
    await send("it arrived");
    expect(screen.getByText("Retry")).toBeInTheDocument();
    await goTo("/agents");
    await switchTo(A);
    expect(screen.getAllByText("it arrived")).toHaveLength(1);
    expect(screen.queryByText("Retry")).toBeNull();
  });

  it("is shown in a chat that has no messages yet", async () => {
    server.sent[A] = [];
    await open(A);
    api.sendMessage.mockImplementationOnce(offline);
    await send("the first words");
    expect(screen.getByText("the first words")).toBeInTheDocument();
    expect(screen.getByText("Retry")).toBeInTheDocument();
  });

  it.each(["still open", "left"])("goes back into the input field with its files if it was for later (chat %s)", async (chat) => {
    await open(A);
    type("tomorrow, please");
    await attach("plan.txt");
    const request = reply();
    api.sendMessage.mockImplementationOnce(() => request.promise);
    await press(screen.getByTitle("Send later"));
    await press(screen.getByText("Tomorrow"));
    expect(api.sendMessage).toHaveBeenCalledWith(A, "tomorrow, please\n[Attached file: /uploads/plan.txt]",
      { id: expect.any(String), scheduled_at: expect.any(String) });
    expect(composer()).toHaveValue("");
    if (chat === "left") await goTo("/agents");
    request.reject(new Error("Failed to fetch"));
    await settle();
    if (chat === "left") await switchTo(A);
    expect(composer()).toHaveValue("tomorrow, please");
    expect(screen.getByText("plan.txt")).toBeInTheDocument();
  });
});

describe("a message for later", () => {
  it("is still there if the app was closed before the server answered", async () => {
    const view = await open(A);
    type("tomorrow, please");
    api.sendMessage.mockImplementationOnce(() => new Promise(() => {}));
    await press(screen.getByTitle("Send later"));
    await press(screen.getByText("Tomorrow"));
    view.unmount();

    vi.resetModules(); // a new page load
    const { default: Page } = await import("./AgentChatPage");
    const { ToastProvider: Toasts } = await import("../contexts/ToastContext");
    render(<MemoryRouter><Toasts><Page agentId={A} theme="dark" onToggleTheme={() => {}} /></Toasts></MemoryRouter>);
    await settle();
    const shown = [composer().value, ...screen.queryAllByText("tomorrow, please").map((element) => element.textContent)];
    expect(shown).toContain("tomorrow, please"); // in the input field, or as an undelivered message
  });
});

describe("the edit of a queued message", () => {
  const queued = (content) => ({ id: "q1", role: "USER", status: "queued", source: "web", content, created_at: now() });
  const broadcast = async (type, data) => {
    await act(async () => { for (const handler of [...socket.handlers]) handler({ type, data }); });
    await settle(100);
  };
  const EDITED = "use the big model, but never touch the raw data";
  async function edit(text) {
    server.queue[A] = [queued("use the big model")];
    await open(A);
    await act(async () => fireEvent.doubleClick(screen.getByText("use the big model").closest(".rounded-2xl")));
    await press(screen.getByTitle("Edit"));
    type(text);
  }

  it("goes into the draft if the message was sent in the meantime", async () => {
    localStorage.setItem(`draft:chat:${A}`, "something else");
    await edit(EDITED);
    server.queue[A] = [];
    await broadcast("message_sent", { agent_id: A, message_id: "q1" });
    expect(composer()).toHaveValue(`something else\n${EDITED}`);
    expect(document.body).toHaveTextContent("no longer in the queue");
  });

  it("leaves the draft alone if nothing was changed", async () => {
    await edit("use the big model");
    server.queue[A] = [];
    await broadcast("message_sent", { agent_id: A, message_id: "q1" });
    expect(composer()).toHaveValue("");
  });

  it("goes together with the message if the user deletes it", async () => {
    await edit(EDITED);
    await act(async () => fireEvent.doubleClick(document.querySelector("[data-msg-type=queued_msg] .rounded-2xl")));
    server.queue[A] = [];
    await press(screen.getByTitle("Delete"));
    expect(api.deleteMessage).toHaveBeenCalledWith(A, "q1");
    expect(composer()).toHaveValue("");
  });

  it("is not lost if the chat is left before it is saved", async () => {
    await edit(EDITED);
    await switchTo(B);
    expect(composer()).toHaveValue("");
    await switchTo(A);
    expect(composer().value).toContain(EDITED); // still as an edit, or as a draft
  });

  it("stays open if it could not be saved", async () => {
    await edit(EDITED);
    api.updateMessage.mockImplementationOnce(offline);
    await press(screen.getByTitle("Save edit"));
    expect(composer()).toHaveValue(EDITED);
    api.updateMessage.mockResolvedValueOnce({ ...queued(EDITED) });
    await press(screen.getByTitle("Save edit"));
    expect(api.updateMessage).toHaveBeenLastCalledWith(A, "q1", { content: EDITED });
    expect(screen.queryByTitle("Save edit")).toBeNull();
    expect(composer()).toHaveValue("");
  });
});

describe("the state of the agent", () => {
  const update = (data) => act(async () => { for (const handler of [...socket.handlers]) handler({ type: "agent_update", data: { agent_id: A, ...data } }); });
  const works = () => document.querySelector("[data-msg-id=typing]") !== null && document.querySelector(".bg-accent.rounded-full") !== null;

  it("doesn't go back when an older answer comes after the news", async () => {
    await open(A);
    const late = reply();
    api.fetchAgent.mockImplementationOnce(() => late.promise);
    await send("go on"); // refreshes the chat while the agent still rests
    api.fetchAgent.mockImplementation(() => new Promise(() => {})); // no later answer puts it right
    await update({ status: "EXECUTING", has_pending_suggestions: true });
    expect(works()).toBe(true);
    late.resolve(agent(A, { name: "New name" }));
    await settle(1200); // the dots stay for a second anyway
    expect(screen.getByRole("heading")).toHaveTextContent("New name");
    expect(works()).toBe(true);
  });

  it("doesn't go back to the cached one while the chat opens", async () => {
    agentBriefCache.set(A, agent(A));
    const messages = reply();
    api.fetchDisplaySent.mockImplementationOnce(() => messages.promise);
    api.fetchAgent.mockImplementation(() => new Promise(() => {}));
    await open(A);
    await update({ status: "EXECUTING" });
    messages.resolve({ messages: [said("a1", "hello from A")], next_offset: 1000 });
    await settle(1200);
    expect(works()).toBe(true);
  });
});

describe("the stop dialog", () => {
  it("stays open with its note if the agent could not be stopped", async () => {
    server.agents[A] = agent(A, { task_id: "t1" });
    api.fetchTaskV2.mockResolvedValue({ id: "t1", title: "T", status: "EXECUTING" });
    await open(A);
    await press(screen.getByText("Stop"));
    await press(screen.getByText("Redo"));
    const note = () => screen.queryByPlaceholderText(/What should it do differently/);
    fireEvent.change(note(), { target: { value: "use the small model" } });
    const stop = () => press(screen.getAllByText("Stop").at(-1));

    api.stopAgent.mockImplementationOnce(offline);
    await stop();
    expect(note()).toHaveValue("use the small model");

    await stop();
    expect(api.stopAgent).toHaveBeenLastCalledWith(A, expect.objectContaining({ incompleteReason: "use the small model" }));
    expect(screen.queryByText("Stop this agent?")).toBeNull();
  });

  describe("whose note isn't complete yet", () => {
    // The dialog may wait, ask or take no tap; but no part of the note may be missing.
    const note = () => screen.queryByPlaceholderText(/What should it do differently/);
    const stop = async () => { if (note()) await press(screen.getAllByText("Stop").at(-1)); };
    const sentNotes = () => api.stopAgent.mock.calls.map(([, { incompleteReason }]) => incompleteReason);
    const attachToNote = async (name) => {
      const picker = [...document.querySelectorAll("input[type=file]")].at(-1);
      await act(async () => fireEvent.change(picker, { target: { files: [new File(["x"], name, { type: "text/plain" })] } }));
      await settle();
    };
    beforeEach(async () => {
      vi.stubGlobal("confirm", () => false);
      server.agents[A] = agent(A, { task_id: "t1" });
      api.fetchTaskV2.mockResolvedValue({ id: "t1", title: "T", status: "EXECUTING" });
      api.refineVoiceText.mockImplementation(async (text) => ({ text }));
      await open(A);
      await press(screen.getByText("Stop"));
      await press(screen.getByText("Redo"));
      fireEvent.change(note(), { target: { value: "look at this" } });
    });
    afterEach(() => vi.unstubAllGlobals());

    it("doesn't leave out a file that is still uploading", async () => {
      const upload = reply();
      api.uploadFile.mockImplementationOnce(() => upload.promise);
      await attachToNote("plan.txt");
      await stop();
      upload.resolve({ path: "/uploads/plan.txt" });
      await settle();
      await stop();
      expect(sentNotes()).toEqual(["look at this\n[Attached file: /uploads/plan.txt]"]);
    });

    it("says so if a file didn't arrive", async () => {
      api.uploadFile.mockRejectedValueOnce(new Error("File too large"));
      await attachToNote("plan.txt");
      expect(document.body).toHaveTextContent("File too large");
    });

    it("doesn't leave out what is still being transcribed", async () => {
      const transcript = reply();
      api.transcribeVoice.mockImplementationOnce(() => transcript.promise);
      await press(screen.getAllByTitle("Start voice input").at(-1));
      await press(screen.getByTitle("Stop recording"));
      await stop();
      transcript.resolve({ text: "and take the other road" });
      await settle();
      await stop();
      expect(sentNotes()).toEqual(["look at this and take the other road"]);
    });

    it("says so if it couldn't be transcribed, because the next tap sends the recording again", async () => {
      api.transcribeVoice.mockRejectedValueOnce(new Error("Failed to fetch"));
      await press(screen.getAllByTitle("Start voice input").at(-1));
      await press(screen.getByTitle("Stop recording"));
      expect(document.body).toHaveTextContent("Couldn't turn that into text");
    });
  });
});
