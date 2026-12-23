import { beforeEach, describe, expect, it, vi } from "vitest";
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
    api.sendMessage.mockClear();
    await press(screen.getByText("Retry"));
    expect(api.sendMessage.mock.calls).toEqual([[A, "for A only"]]);
    expect(screen.queryByText("Retry")).toBeNull();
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
    await press(screen.getByTitle("Schedule message for later"));
    await press(screen.getByText("Tomorrow"));
    expect(api.sendMessage).toHaveBeenCalledWith(A, "tomorrow, please\n[Attached file: /uploads/plan.txt]",
      { scheduled_at: expect.any(String) });
    expect(composer()).toHaveValue("");
    if (chat === "left") await goTo("/agents");
    request.reject(new Error("Failed to fetch"));
    await settle();
    if (chat === "left") await switchTo(A);
    expect(composer()).toHaveValue("tomorrow, please");
    expect(screen.getByText("plan.txt")).toBeInTheDocument();
  });
});
