import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../contexts/ToastContext";
import { createTaskV2, transcribeVoice } from "../lib/api";
import NewTaskPage from "./NewTaskPage";

// The New Task sheet with its real recorder. NewTaskPage.test.jsx has the rest.

vi.mock("../lib/api", () => ({
  createTaskV2: vi.fn(),
  dispatchTask: vi.fn().mockResolvedValue({}),
  uploadFile: vi.fn(),
  generateWorktreeName: vi.fn(),
  transcribeVoice: vi.fn(),
  refineVoiceText: async (text) => ({ text }),
  fetchProjects: vi.fn().mockResolvedValue([]),
  getMediaToken: () => null,
}));
const jobs = vi.hoisted(() => new Map()); // IndexedDB, which jsdom doesn't have
vi.mock("../lib/voiceStore", async (original) => ({
  ...(await original()),
  getVoiceJob: async (key) => jobs.get(key) || null,
  saveVoiceJob: async (key, data) => { jobs.set(key, { key, ...data }); },
  deleteVoiceJob: async (key) => { jobs.delete(key); },
  claimVoiceJob: async (key) => {
    const job = jobs.get(key) || null;
    jobs.delete(key);
    return job;
  },
}));
class Recorder {
  static isTypeSupported() { return true; }
  state = "inactive";
  mimeType = "audio/webm";
  start() { this.state = "recording"; this.ondataavailable({ data: new Blob([new Uint8Array(5000)]) }); }
  stop() { this.state = "inactive"; setTimeout(() => this.onstop(), 0); }
}
class Audio {
  state = "running";
  createMediaStreamSource() { return { connect() {} }; }
  createAnalyser() { return {}; }
  async close() {}
}

const closed = vi.fn();
let app;
const App = ({ open }) => (
  <MemoryRouter>
    <ToastProvider>{open && <NewTaskPage onClose={closed} contextPath="/agents" />}</ToastProvider>
  </MemoryRouter>
);
/** Let everything happen that is on its way; a sheet that was told to close is gone then. */
async function wait() {
  await act(async () => vi.advanceTimersByTimeAsync(300));
  if (closed.mock.calls.length) app.rerender(<App open={false} />);
  closed.mockClear();
  await act(async () => vi.advanceTimersByTimeAsync(50));
}
const openSheet = async () => { app.rerender(<App open />); await wait(); };
const text = () => screen.queryByPlaceholderText("Describe what needs to be done...");
const tap = async (title) => { await act(async () => fireEvent.click(screen.getByTitle(title))); await wait(); };

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.stubGlobal("MediaRecorder", Recorder);
  vi.stubGlobal("AudioContext", Audio);
  vi.stubGlobal("confirm", () => false);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true, value: { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) },
  });
  localStorage.clear();
  localStorage.setItem("draft:new-task:project", "demo");
  jobs.clear();
  closed.mockReset();
  createTaskV2.mockReset().mockResolvedValue({ id: "T1" });
  app = render(<App open={false} />);
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); delete navigator.mediaDevices; });

describe("what is spoken into the New Task sheet", () => {
  // The sheet may wait, ask or take no tap; but the words belong to this task, not to the next one.
  it.each([/^Launch agent/, "Save to inbox & close"])("is not left for the next task (%s)", async (finish) => {
    let answer;
    transcribeVoice.mockImplementation(() => new Promise((resolve) => { answer = () => resolve({ text: "but not on the live server" }); }));
    await openSheet();
    await act(async () => fireEvent.change(text(), { target: { value: "fix the login" } }));
    await tap("Voice input");
    await tap("Stop recording");
    await tap(finish);
    answer();
    await wait();
    if (text()) await tap(finish);

    await openSheet();
    expect(text()).toHaveValue("");
    expect(createTaskV2.mock.calls.map(([task]) => task.description)).toEqual(["fix the login but not on the live server"]);
  });
});
