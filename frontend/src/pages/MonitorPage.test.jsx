import { expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { truncateLogs } from "../lib/api";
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
vi.mock("../components/UpdateSettings", () => ({ default: () => null }));

it("names the dispatcher when it is what doesn't work", () => {
  monitor.health = { status: "ok", db: "ok", claude_cli: "ok", dispatcher: "ok" };
  const { rerender } = render(<MonitorPage />);
  expect(screen.queryByText("Agents")).toBeNull();

  monitor.health = { status: "degraded", db: "ok", claude_cli: "ok", dispatcher: "error" };
  rerender(<MonitorPage theme="dark" />);
  expect(screen.getByText("Agents").nextSibling.textContent).toBe("error");
});

it("says why the logs couldn't be emptied", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  monitor.storageStats = { total_bytes: 60 << 20, categories: [{ name: "Logs", size_bytes: 60 << 20, color: "gray" }] };
  truncateLogs.mockRejectedValueOnce(new Error("The disk is full."));
  render(<MonitorPage />);
  fireEvent.click(screen.getByTitle("Empty the logs"));
  expect(await screen.findByText("Couldn't empty the logs: The disk is full.")).toBeInTheDocument();
});
