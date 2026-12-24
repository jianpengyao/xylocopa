import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { browser, buttons, fakeServer, openApp, Refused, settle, tap } from "../lib/fakeServer.testutil";
import MonitorPage from "./MonitorPage";

// The page with its real data, while the server fails. MonitorPage.test.jsx has the rest.

vi.mock("../components/SecuritySettings", () => ({ default: () => null }));
vi.mock("../components/RemoteMcpSettings", () => ({ default: () => null }));

const working = {
  "GET /api/system/stats": { cpu: { cores: 8, usage_pct: 10, load_1m: 0.5 } },
  "GET /api/system/storage": { total_bytes: 2048, categories: [{ name: "Backups", size_bytes: 2048, color: "amber" }] },
  "GET /api/telemetry": { enabled: true, env_locked: false },
};
const locked = () => { throw new Refused(500, "Database is locked"); };
const telemetry = () => document.querySelector("[aria-label='Toggle anonymous telemetry']");

let server;
beforeEach(() => {
  browser();
  server = fakeServer(working);
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const open = () => openApp({ "/monitor": <MonitorPage theme="dark" onToggleTheme={() => {}} /> }, "/monitor");

it("says which parts couldn't be loaded, and shows each after its Retry", async () => {
  for (const route of Object.keys(working)) server.routes[route] = locked;
  await open();
  expect(screen.getAllByText("Couldn't load it: Database is locked")).toHaveLength(2);
  expect(screen.getByText("Couldn't load this setting: Database is locked")).toBeInTheDocument();
  expect(telemetry()).toBeNull(); // it would say "off"
  Object.assign(server.routes, working);
  await tap(buttons("Retry")[0]);
  expect(screen.getByText("CPU (8 cores)")).toBeInTheDocument();
  expect(screen.getByText("Backups")).toBeInTheDocument();
  await tap(buttons("Retry")[0]);
  expect(telemetry()).toHaveAttribute("aria-checked", "true");
  expect(screen.queryByText(/Couldn't load/)).toBeNull();
});

it("keeps what it shows while the server is away", async () => {
  await open();
  for (const route of Object.keys(working)) server.routes[route] = locked;
  await settle(30000);
  expect(screen.getByText("CPU (8 cores)")).toBeInTheDocument();
  expect(screen.getByText("Backups")).toBeInTheDocument();
  expect(screen.queryByText(/Couldn't load/)).toBeNull();
});
