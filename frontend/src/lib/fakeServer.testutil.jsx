// A server for tests of whole pages: it answers fetch() and holds the other end
// of the WebSocket. The pages, contexts and lib/api.js are the real ones.
import { act, fireEvent, render } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { vi } from "vitest";
import { AgentsProvider } from "../contexts/AgentsContext";
import { AuthProvider } from "../contexts/AuthContext";
import { FoldersProvider } from "../contexts/FoldersContext";
import { HealthProvider } from "../contexts/HealthContext";
import { InboxTasksProvider } from "../contexts/InboxTasksContext";
import { MonitorProvider } from "../contexts/MonitorContext";
import { ToastProvider } from "../contexts/ToastContext";
import { UnreadProvider } from "../contexts/UnreadContext";
import { WebSocketProvider } from "../contexts/WebSocketContext";
import { agentBriefCache, projectBriefCache, projectDetailCache, taskBriefCache, taskDetailCache } from "./detailCache";

/** What a route answers with an error status: `throw new Refused(409, "why")`. */
export class Refused extends Error {
  constructor(status, detail) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
    Object.assign(this, { status, detail });
  }
}

const EMPTY = {
  "GET /api/health": { status: "ok", db: "ok", claude_cli: "ok" },
  "GET /api/agents": [],
  "GET /api/agents/unread-list": { agents: [] },
  "GET /api/unlinked-sessions": [],
  "GET /api/projects": [],
  "GET /api/projects/folders": [],
  "GET /api/projects/trash": [],
  "GET /api/projects/claudemd-pending": { count: 0, projects: [] },
  "GET /api/v2/tasks": [],
  "GET /api/v2/tasks/counts": {},
  "GET /api/system/stats": {},
  "GET /api/system/storage": {},
  "GET /api/system/token-usage": {},
};

/**
 * routes: { "PUT /api/agents/:id/read": answer }. An answer is what the server
 * sends as JSON, or a function ({ params, query, body }) => answer that may be
 * async and may throw Refused. A route that isn't there is a 404.
 */
export function fakeServer(routes = {}) {
  const server = { routes: { ...EMPTY, ...routes }, requests: [], sockets: [], offline: false };

  const find = (method, path) => {
    const exact = server.routes[`${method} ${path}`];
    if (exact !== undefined) return { answer: exact, params: {} };
    for (const [route, answer] of Object.entries(server.routes)) {
      const [m, pattern] = route.split(" ");
      if (m !== method || !pattern.includes(":")) continue;
      const names = [];
      const re = new RegExp(`^${pattern.replace(/:(\w+)/g, (_, name) => { names.push(name); return "([^/]+)"; })}$`);
      const hit = path.match(re);
      if (hit) return { answer, params: Object.fromEntries(names.map((name, i) => [name, decodeURIComponent(hit[i + 1])])) };
    }
    return null;
  };

  vi.stubGlobal("fetch", async (input, opts = {}) => {
    if (server.offline) throw new TypeError("Failed to fetch");
    const url = new URL(String(input), "http://localhost");
    const method = opts.method || "GET";
    const query = Object.fromEntries(url.searchParams);
    let body = opts.body;
    try { body = JSON.parse(opts.body); } catch { /* a form, or no body */ }
    const headers = opts.headers || {};
    server.requests.push({ route: `${method} ${url.pathname}`, query, body, headers });
    const json = (status, value) => new Response(JSON.stringify(value), { status });
    try {
      const found = find(method, url.pathname);
      if (!found) throw new Refused(404, `no such route in this test: ${method} ${url.pathname}`);
      const { answer, params } = found;
      return json(200, (typeof answer === "function" ? await answer({ params, query, body, headers }) : answer) ?? {});
    } catch (err) {
      if (err instanceof Refused) return json(err.status, { detail: err.detail });
      throw err;
    }
  });

  vi.stubGlobal("WebSocket", class {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSED = 3;
    readyState = 0;
    constructor() {
      server.sockets.push(this);
      queueMicrotask(() => act(() => {
        if (this.readyState !== 0) return;
        this.readyState = server.offline ? 3 : 1;
        if (server.offline) this.onclose?.({});
        else this.onopen?.({});
      }));
    }
    send(text) { if (text === "ping") this.onmessage?.({ data: '{"type":"pong"}' }); }
    close() { if (this.readyState !== 3) { this.readyState = 3; this.onclose?.({}); } }
  });

  /** An event to every open page, e.g. push("agent_update", { agent_id, status }). */
  server.push = (type, data) => act(async () => {
    for (const ws of server.sockets) if (ws.readyState === 1) ws.onmessage?.({ data: JSON.stringify({ type, data }) });
  });
  /** The requests of one route so far, all of them or those with this method and path. */
  server.asked = (route) => server.requests.filter((r) => r.route === route);
  return server;
}

/** Everything that changes something on the server, as "METHOD path". */
export const writes = (server) => server.requests.map((r) => r.route).filter((r) => !r.startsWith("GET ") && !r.includes("/api/debug/"));

const NO_AUTH = { authReady: true, authDisabled: true, session: null, idleTimeoutMinutes: null, refresh: async () => null };

// eslint-disable-next-line react-refresh/only-export-components -- a helper for tests is never refreshed
function Where() {
  const { pathname, search } = useLocation();
  return <output data-testid="where">{pathname + search}</output>;
}

/** The pages in `routes` ({ path: element }) inside the providers of App.jsx, open at `path`. */
export async function openApp(routes, path) {
  for (const cache of [agentBriefCache, projectBriefCache, projectDetailCache, taskBriefCache, taskDetailCache]) cache.clear();
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <ToastProvider><AuthProvider value={NO_AUTH}><WebSocketProvider><HealthProvider><MonitorProvider><UnreadProvider>
        <AgentsProvider><FoldersProvider><InboxTasksProvider>
          <Where />
          <Routes>
            {Object.entries(routes).map(([at, element]) => <Route key={at} path={at} element={element} />)}
            <Route path="*" element={null} />
          </Routes>
        </InboxTasksProvider></FoldersProvider></AgentsProvider>
      </UnreadProvider></MonitorProvider></HealthProvider></WebSocketProvider></AuthProvider></ToastProvider>
    </MemoryRouter>,
  );
  await settle();
  return view;
}

/** The address of the page that is open. */
export const where = () => document.querySelector("[data-testid=where]").textContent;

/** The one button with this text, label or tooltip. Much faster than getByRole() on a whole page. */
export function button(name) {
  const found = buttons(name);
  if (found.length !== 1) throw new Error(`${found.length} buttons "${name}" on the page: ${buttons(/./).map((b) => b.textContent.trim() || b.title).join(" | ")}`);
  return found[0];
}
export const buttons = (name) => [...document.querySelectorAll("button")].filter((b) => (
  [b.textContent.trim(), b.title, b.getAttribute("aria-label") || ""].some((s) => (name instanceof RegExp ? name.test(s) : s === name))));

/** Lets every answer arrive that is on its way. Needs useFakeTimers(). */
export const settle = (ms = 0) => act(async () => {
  for (let i = 0; i < 10; i++) await vi.advanceTimersByTimeAsync(0);
  if (ms) await vi.advanceTimersByTimeAsync(ms);
});

/** A tap with a finger or a click with the mouse: cards listen to the pointer, buttons to the click. */
export async function tap(element) {
  await act(async () => {
    fireEvent.pointerDown(element);
    fireEvent.pointerUp(element);
    fireEvent.click(element);
  });
  await settle();
}

export async function longPress(element) {
  fireEvent.pointerDown(element);
  await settle(600);
  fireEvent.pointerUp(element);
}

export async function type(field, value) {
  await act(async () => fireEvent.change(field, { target: { value } }));
  await settle();
}

/** For beforeEach: browser features that jsdom doesn't have, an empty storage and a clock that tests move. */
export function browser() {
  localStorage.clear();
  sessionStorage.clear();
  vi.useFakeTimers();
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (media) => ({ matches: false, media, addEventListener() {}, removeEventListener() {} }));
  Element.prototype.scrollIntoView = vi.fn();
  for (const level of ["log", "info", "warn"]) vi.spyOn(console, level).mockImplementation(() => {});
}
