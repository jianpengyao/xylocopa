import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

// Touch device: the key bar (with Paste) renders. Set before the module loads.
vi.hoisted(() => { window.ontouchstart = null; });

// xterm stub that keeps the OSC handlers, so tests can feed OSC 52.
const xterm = vi.hoisted(() => ({ current: null }));
vi.mock("@xterm/xterm", () => ({
  Terminal: class {
    constructor() {
      this.cols = 80;
      this.rows = 24;
      this.options = {};
      this.osc = {};
      this.pasted = [];
      this.rowsText = [];
      this.parser = { registerOscHandler: (id, cb) => { this.osc[id] = cb; return { dispose() {} }; } };
      this.buffer = {
        active: {
          get length() { return xterm.current.rowsText.length; },
          getLine: (i) => ({ isWrapped: false, translateToString: () => this.rowsText[i] }),
        },
      };
      xterm.current = this;
    }
    loadAddon() {}
    open() {}
    onData(cb) { this.dataCb = cb; }
    paste(text) { this.pasted.push(text); }
    write() {}
    reset() {}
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
  close() { this.readyState = MockWebSocket.CLOSED; }
}

const AUTH_OFF = { authReady: true, authDisabled: true, session: null, idleTimeoutMinutes: 30, refresh: async () => null };
const b64 = (text) => btoa(String.fromCharCode(...new TextEncoder().encode(text)));
const LOGIN_URL = "https://claude.ai/oauth/authorize?code=true&client_id=9d1c";

function renderTerminal(props = {}) {
  return render(
    <AuthProvider value={AUTH_OFF}>
      <TerminalOverlay agentId="agent0001" agentName="a1" onClose={() => {}} {...props} />
    </AuthProvider>,
  );
}

// What tmux delivers for one Claude Code copy: `load-buffer -w` and the passthrough.
const osc52 = (data) => act(() => { xterm.current.osc[52](data); });

let writeText;
let readText;

beforeEach(() => {
  MockWebSocket.instances = [];
  vi.stubGlobal("WebSocket", MockWebSocket);
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  // lib/themes reads the colour scheme
  vi.stubGlobal("matchMedia", () => ({ matches: false, addEventListener() {}, removeEventListener() {} }));
  writeText = vi.fn(() => Promise.resolve());
  readText = vi.fn(() => Promise.resolve("pasted text"));
  Object.defineProperty(navigator, "clipboard", { value: { writeText, readText }, configurable: true });
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete navigator.clipboard;
});

describe("TerminalOverlay shell mode", () => {
  it("attaches to the shared shell, not to an agent", () => {
    renderTerminal({ shell: true, agentId: undefined, agentName: undefined });
    expect(MockWebSocket.instances).toHaveLength(1);
    expect(MockWebSocket.instances[0].url).toMatch(/\/ws\/terminal-shell$/);
    expect(screen.getByText("Terminal")).toBeInTheDocument();
    expect(screen.getByText(/tmux xylocopa-shell/)).toBeInTheDocument();
  });

  it("still attaches an agent terminal to its agent", () => {
    renderTerminal();
    expect(MockWebSocket.instances[0].url).toMatch(/\/ws\/terminal\/agent0001$/);
  });
});

describe("TerminalOverlay clipboard", () => {
  it("copies what a program sends with OSC 52, once for tmux's double delivery", async () => {
    renderTerminal();
    osc52(`;${b64(LOGIN_URL)}`);
    osc52(`c;${b64(LOGIN_URL)}`);
    await screen.findByText("Copied to clipboard");
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith(LOGIN_URL);
  });

  it("never answers a program's clipboard query", () => {
    renderTerminal();
    osc52("c;?");
    expect(writeText).not.toHaveBeenCalled();
    expect(readText).not.toHaveBeenCalled();
  });

  it("offers a Copy button when the browser refuses a copy no tap started", async () => {
    writeText.mockImplementationOnce(() => Promise.reject(Object.assign(new Error("denied"), { name: "NotAllowedError" })));
    renderTerminal();
    osc52(`c;${b64(LOGIN_URL)}`);

    await screen.findByText("Copy from terminal");
    expect(screen.getByText(LOGIN_URL)).toBeInTheDocument();
    fireEvent.pointerUp(screen.getByRole("button", { name: "Copy" }));
    await screen.findByText("Copied to clipboard");
    expect(writeText).toHaveBeenCalledTimes(2);
    expect(writeText).toHaveBeenLastCalledWith(LOGIN_URL);
  });

  it("pastes the clipboard into the terminal from the key bar", async () => {
    renderTerminal();
    fireEvent.pointerUp(screen.getByRole("button", { name: "Paste" }));
    await waitFor(() => expect(xterm.current.pasted).toEqual(["pasted text"]));
  });

  it("explains when the clipboard can't be read", async () => {
    readText.mockImplementationOnce(() => Promise.reject(new Error("denied")));
    renderTerminal();
    fireEvent.pointerUp(screen.getByRole("button", { name: "Paste" }));
    await screen.findByText(/Can't read the clipboard/);
    expect(xterm.current.pasted).toEqual([]);
  });

  it("shows the screen as selectable text and copies all of it", async () => {
    renderTerminal();
    xterm.current.rowsText = ["$ claude", "Use the url below to sign in (c to copy)", LOGIN_URL, ""];
    fireEvent.click(screen.getByRole("button", { name: "Select text" }));

    const text = screen.getByTestId("terminal-select-text");
    expect(text.textContent).toBe(`$ claude\nUse the url below to sign in (c to copy)\n${LOGIN_URL}`);
    fireEvent.click(screen.getByRole("button", { name: "Copy all" }));
    await screen.findByText("Copied to clipboard");
    expect(writeText).toHaveBeenCalledWith(text.textContent);

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByTestId("terminal-select-text")).toBeNull();
  });
});
