import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";

// Touch device: the key bar (with Paste) renders. Set before the module loads.
vi.hoisted(() => { window.ontouchstart = null; });

// xterm stub that pastes like xterm.js: \r?\n → \r, bracketed while the mode
// is on. tmux's redraw turns the mode on (ESC[?2004h); reset() turns it off.
const xterm = vi.hoisted(() => ({ current: null }));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    constructor() {
      this.cols = 80;
      this.rows = 24;
      this.options = {};
      this.modes = { bracketedPasteMode: false };
      xterm.current = this;
    }
    loadAddon() {}
    open(el) {
      this.textarea = document.createElement("textarea");
      el.appendChild(this.textarea);
    }
    onData(cb) { this.dataCb = cb; }
    paste(text) {
      const data = text.replace(/\r?\n/g, "\r");
      this.dataCb(this.modes.bracketedPasteMode ? `\x1b[200~${data}\x1b[201~` : data);
    }
    write(data, cb) {
      const s = typeof data === "string" ? data : new TextDecoder().decode(data);
      if (s.includes("\x1b[?2004h")) this.modes.bracketedPasteMode = true;
      if (s.includes("\x1b[?2004l")) this.modes.bracketedPasteMode = false;
      if (cb) setTimeout(cb, 0);
    }
    reset() { this.modes.bracketedPasteMode = false; }
    focus() {}
    blur() {}
    dispose() {}
  },
}));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit() {} } }));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

import TerminalOverlay from "./TerminalOverlay";
import { AuthProvider } from "../contexts/AuthContext";

class MockWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;
  static instances = [];
  constructor(url) {
    this.url = url;
    this.readyState = MockWebSocket.CONNECTING;
    this.sent = [];
    MockWebSocket.instances.push(this);
  }
  send(data) { this.sent.push(data); }
  close() {
    if (this.readyState === MockWebSocket.CLOSED) return;
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code: 1005, reason: "" });
  }
  _open() { this.readyState = MockWebSocket.OPEN; this.onopen?.(); }
  _drop(code, reason) { this.readyState = MockWebSocket.CLOSED; this.onclose?.({ code, reason }); }
}
const sockets = () => MockWebSocket.instances;
const last = () => sockets()[sockets().length - 1];

const AUTH_OFF = { authReady: true, authDisabled: true, session: null, idleTimeoutMinutes: 30, refresh: async () => null };
const advance = (ms) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

// tmux's attach redraw, with bracketed paste on as bash's and Claude Code's prompts ask.
const REDRAW = new TextEncoder().encode("\x1b[?2004h\x1b[H\x1b[2J$ ").buffer;
const frame = (ws, data = REDRAW) => act(() => { ws.onmessage?.({ data }); });
const pong = (ws) => frame(ws, '{"type": "pong"}');
const messages = (ws) => ws.sent.map((s) => JSON.parse(s));
const inputs = (ws) => messages(ws).filter((m) => m.type === "input").map((m) => m.data);
const pings = (ws) => messages(ws).filter((m) => m.type === "ping").length;
const bracketed = (text) => `\x1b[200~${text}\x1b[201~`;

let hidden;
let clipboardText;

const renderTerminal = () =>
  render(
    <AuthProvider value={AUTH_OFF}>
      <TerminalOverlay shell onClose={() => {}} />
    </AuthProvider>,
  );
// The key bar's Paste reads the clipboard on pointerup.
const tapPaste = async () => {
  fireEvent.pointerUp(screen.getByRole("button", { name: "Paste" }));
  await advance(0);
};
// Open, tmux redraws, and the redraw settles.
const attach = async (ws) => {
  act(() => ws._open());
  await frame(ws);
  await advance(1100);
};
const setHidden = (h) => act(() => {
  hidden = h;
  document.dispatchEvent(new Event("visibilitychange"));
});
// Back from another app after `ms` away.
const awayFor = async (ms) => {
  setHidden(true);
  await advance(ms);
  setHidden(false);
};

beforeEach(() => {
  vi.useFakeTimers();
  MockWebSocket.instances = [];
  vi.stubGlobal("WebSocket", MockWebSocket);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  // lib/themes reads the colour scheme
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  hidden = false;
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  clipboardText = "echo hi";
  Object.defineProperty(navigator, "clipboard", {
    value: { readText: vi.fn(() => Promise.resolve(clipboardText)), writeText: vi.fn(() => Promise.resolve()) },
    configurable: true,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  delete navigator.clipboard;
  delete document.hidden;
});

describe("TerminalOverlay paste while the terminal is not attached", () => {
  it("holds a paste made while connecting, then sends it once tmux has redrawn", async () => {
    renderTerminal();
    const ws = last();
    await tapPaste();
    expect(screen.getByText(/Waiting for the connection/)).toBeInTheDocument();
    act(() => ws._open());
    expect(inputs(ws)).toEqual([]); // open, but tmux hasn't redrawn yet
    await frame(ws);
    await advance(1100);
    expect(inputs(ws)).toEqual([bracketed("echo hi")]);
    expect(screen.getByText("Pasted")).toBeInTheDocument();
    expect(screen.getByText("7 characters")).toBeInTheDocument();
  });

  it("brackets a paste made during a re-attach, while xterm's mode is still reset", async () => {
    renderTerminal();
    await attach(last());
    act(() => last()._drop(1006, ""));
    await advance(800); // the retry: reset() and a new socket
    expect(sockets()).toHaveLength(2);
    expect(xterm.current.modes.bracketedPasteMode).toBe(false);
    clipboardText = "echo one\necho two";
    await tapPaste();
    const ws2 = last();
    expect(inputs(ws2)).toEqual([]);
    await attach(ws2);
    // Unbracketed, bash would run each line and Claude Code would submit the first.
    expect(inputs(ws2)).toEqual([bracketed("echo one\recho two")]);
  });

  it("keeps what is typed after a held paste behind it", async () => {
    renderTerminal();
    const ws = last();
    await tapPaste();
    act(() => xterm.current.dataCb("\r")); // Return, while the paste waits
    await attach(ws);
    expect(inputs(ws)).toEqual([bracketed("echo hi"), "\r"]);
  });

  it("pastes once when Paste is tapped again while waiting", async () => {
    renderTerminal();
    const ws = last();
    await tapPaste();
    await tapPaste();
    await attach(ws);
    expect(inputs(ws)).toEqual([bracketed("echo hi")]);
  });

  it("drops held pastes when reconnecting is given up, and says so", async () => {
    renderTerminal();
    await tapPaste();
    for (let i = 0; i < 4; i++) { // first attempt + 3 retries
      const ws = last();
      act(() => ws._open());
      act(() => ws._drop(1006, ""));
      await advance(5000);
    }
    expect(screen.getByText("Connection lost")).toBeInTheDocument();
    expect(screen.getByText("Not connected. Nothing was pasted.")).toBeInTheDocument();
    for (const ws of sockets()) expect(inputs(ws)).toEqual([]);
  });
});

describe("TerminalOverlay paste into an attached terminal", () => {
  it("sends it right away and confirms it without showing the text", async () => {
    renderTerminal();
    const ws = last();
    await attach(ws);
    clipboardText = "sk_fake_123";
    await tapPaste();
    expect(inputs(ws)).toEqual([bracketed("sk_fake_123")]);
    expect(screen.getByText("Pasted")).toBeInTheDocument();
    expect(screen.getByText("11 characters")).toBeInTheDocument();
    expect(screen.queryByText(/sk_fake_123/)).toBeNull();
  });

  it("says when the clipboard has no text", async () => {
    renderTerminal();
    await attach(last());
    clipboardText = "";
    await tapPaste();
    expect(screen.getByText(/Nothing to paste/)).toBeInTheDocument();
    expect(inputs(last())).toEqual([]);
  });

  it("routes the system's paste (⌘V, the iOS menu) the same way, ahead of xterm's handler", async () => {
    renderTerminal();
    const ws = last();
    const xtermOwn = vi.fn();
    xterm.current.textarea.addEventListener("paste", xtermOwn);
    const systemPaste = (text) => {
      const e = new Event("paste", { bubbles: true, cancelable: true });
      e.clipboardData = { getData: () => text };
      act(() => { xterm.current.textarea.dispatchEvent(e); });
      return e;
    };
    const e = systemPaste("echo sys"); // before the attach: held
    expect(e.defaultPrevented).toBe(true);
    expect(xtermOwn).not.toHaveBeenCalled();
    expect(screen.getByText(/Waiting for the connection/)).toBeInTheDocument();
    await attach(ws);
    systemPaste("echo again"); // attached: straight through
    expect(inputs(ws)).toEqual([bracketed("echo sys"), bracketed("echo again")]);
  });
});

describe("TerminalOverlay paste after coming back to the app", () => {
  it("socket still open: pastes wait for the server to answer a ping", async () => {
    renderTerminal();
    const ws = last();
    await attach(ws);
    await awayFor(5000);
    expect(pings(ws)).toBe(1);
    await tapPaste();
    expect(inputs(ws)).toEqual([]);
    await pong(ws);
    expect(inputs(ws)).toEqual([bracketed("echo hi")]);
    await advance(5000);
    expect(sockets()).toHaveLength(1);
  });

  it("no answer: re-attaches and pastes there, nothing into the dead socket", async () => {
    renderTerminal();
    const ws = last();
    await attach(ws);
    await awayFor(5000);
    await tapPaste();
    await advance(2500);
    expect(sockets()).toHaveLength(2);
    expect(inputs(ws)).toEqual([]);
    await attach(last());
    expect(inputs(last())).toEqual([bracketed("echo hi")]);
  });

  it("a moment away (under a second) is not checked", async () => {
    renderTerminal();
    const ws = last();
    await attach(ws);
    await awayFor(300);
    expect(pings(ws)).toBe(0);
    await tapPaste();
    expect(inputs(ws)).toEqual([bracketed("echo hi")]);
  });

  it("socket closed while away: the paste waits for the re-attach", async () => {
    renderTerminal();
    await attach(last());
    setHidden(true);
    act(() => last()._drop(1006, "")); // iOS closed it in the background
    await advance(3000);
    setHidden(false); // re-attach starts now
    expect(sockets()).toHaveLength(2);
    await tapPaste();
    await attach(last());
    expect(inputs(last())).toEqual([bracketed("echo hi")]);
  });
});
