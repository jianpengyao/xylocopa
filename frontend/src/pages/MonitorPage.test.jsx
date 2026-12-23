import { expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import MonitorPage from "./MonitorPage";

const monitor = vi.hoisted(() => ({
  refresh: vi.fn(), refreshTokenUsage: vi.fn(), activate: vi.fn(), deactivate: vi.fn(),
}));
vi.mock("../contexts/MonitorContext", () => ({ useMonitor: () => monitor }));
vi.mock("../lib/api", () => ({
  fetchTelemetryStatus: vi.fn().mockResolvedValue(null), setTelemetryEnabled: vi.fn(), truncateLogs: vi.fn(),
}));
vi.mock("../components/PageHeader", () => ({ default: () => null }));
vi.mock("../components/ThemeSettings", () => ({ default: () => null }));
vi.mock("../components/TextSizeSettings", () => ({ default: () => null }));
vi.mock("../components/SecuritySettings", () => ({ default: () => null }));
vi.mock("../components/RemoteMcpSettings", () => ({ default: () => null }));

it("names the dispatcher when it is what doesn't work", () => {
  monitor.health = { status: "ok", db: "ok", claude_cli: "ok", dispatcher: "ok" };
  const { rerender } = render(<MonitorPage />);
  expect(screen.queryByText("Dispatcher")).toBeNull();

  monitor.health = { status: "degraded", db: "ok", claude_cli: "ok", dispatcher: "error" };
  rerender(<MonitorPage theme="dark" />);
  expect(screen.getByText("Dispatcher").nextSibling.textContent).toBe("error");
});
