import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

vi.mock("../lib/api", () => ({ transcribeVoice: vi.fn(), refineVoiceText: async (text) => ({ text }) }));
const jobs = vi.hoisted(() => new Map()); // IndexedDB, which jsdom doesn't have
vi.mock("../lib/voiceStore", () => ({
  getVoiceJob: async (key) => jobs.get(key) || null,
  saveVoiceJob: async (key, data) => { jobs.set(key, { key, ...data }); },
  deleteVoiceJob: async (key) => { jobs.delete(key); },
  claimVoiceJob: async (key) => {
    const job = jobs.get(key) || null;
    jobs.delete(key);
    return job;
  },
}));

import { transcribeVoice } from "../lib/api";
import useVoiceRecorder from "./useVoiceRecorder";

let recorded; // how often the microphone was on
globalThis.MediaRecorder = class {
  static isTypeSupported() { return true; }
  state = "inactive";
  mimeType = "audio/webm";
  start() {
    recorded += 1;
    this.state = "recording";
    this.ondataavailable({ data: new Blob([new Uint8Array(5000)]) });
  }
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

const KEY = "voice:chat:a";
const settle = (ms = 20) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));
const offline = () => Promise.reject(new Error("Failed to fetch"));

let heard, errors;
beforeEach(() => {
  jobs.clear();
  transcribeVoice.mockReset();
  recorded = 0;
  heard = [];
  errors = [];
});
async function open(persistKey = KEY) {
  const hook = renderHook(() => useVoiceRecorder({
    persistKey, onTranscript: (text) => heard.push(text), onError: (message) => errors.push(message),
  }));
  await settle();
  return hook;
}
const tap = async ({ result }) => {
  await act(async () => result.current.toggleRecording());
  await settle();
};
const speak = async (hook) => { await tap(hook); await tap(hook); };

describe("useVoiceRecorder", () => {
  it("transcribes a recording once if its chat is left and opened again meanwhile", async () => {
    const answers = [];
    transcribeVoice.mockImplementation(() => new Promise((resolve) => answers.unshift(resolve)));
    const first = await open();
    await speak(first);
    first.unmount();
    const second = await open();
    expect(second.result.current.voiceLoading).toBe(true); // and shows that it is at it
    for (const answer of answers) {
      answer({ text: "restart the run" });
      await settle();
    }
    second.unmount();
    await open();
    expect(heard).toEqual(["restart the run"]);
    expect(transcribeVoice).toHaveBeenCalledTimes(1);
    expect(jobs.size).toBe(0);
  });

  it("goes on after a reload with a recording that was not transcribed yet", async () => {
    jobs.set(KEY, { key: KEY, status: "pending", audioBlob: new Blob([new Uint8Array(5000)]), mimeType: "audio/webm" });
    transcribeVoice.mockResolvedValue({ text: "restart the run" });
    await open();
    expect(heard).toEqual(["restart the run"]);
    expect(jobs.size).toBe(0);
  });

  it.each([KEY, undefined])("sends the recording again at the next tap after a failure (key %s)", async (key) => {
    transcribeVoice.mockImplementationOnce(offline).mockResolvedValue({ text: "four minutes of talking" });
    const hook = await open(key);
    await speak(hook);
    await tap(hook);
    expect(heard).toEqual(["four minutes of talking"]);
    expect(recorded).toBe(1);
    expect(errors).toEqual(["Transcription failed — tap the microphone to send the recording again."]);
    expect(transcribeVoice.mock.calls[1]).toEqual(transcribeVoice.mock.calls[0]);

    await speak(hook);
    expect(recorded).toBe(2);
    expect(heard).toHaveLength(2);
  });

  it("makes a new recording once the old one failed twice, and says so", async () => {
    transcribeVoice.mockImplementation(offline);
    const hook = await open();
    await speak(hook);
    await tap(hook);
    expect(errors.at(-1)).toBe("Transcription failed again — the next tap makes a new recording.");
    expect(jobs.get(KEY).audioBlob).toBeTruthy(); // for the next visit
    transcribeVoice.mockResolvedValue({ text: "the short version" });
    await speak(hook);
    expect(recorded).toBe(2);
    expect(heard).toEqual(["the short version"]);
  });
});
