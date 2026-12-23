import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";

vi.mock("../lib/api", async (importOriginal) => ({
  ...(await importOriginal()),
  fetchRemoteMcp: vi.fn(),
  setRemoteMcp: vi.fn(),
  createRemoteMcpToken: vi.fn(),
}));

import RemoteMcpSettings from "./RemoteMcpSettings";
import * as api from "../lib/api";

const HOST = "machine.tail1234.ts.net";
const ago = (s) => new Date(Date.now() - s * 1000).toISOString();
const STATUS = ({ tailscale, ...over } = {}) => ({
  enabled: false, running: false, public_host: "", url: "", tier: "inbox", port: 8092,
  token_created_at: null, last_used_at: null, last_refused_at: null,
  tailscale: { installed: true, host: HOST, published: false, in_the_way: "", ...tailscale },
  ...over,
});
const ON = (over) => STATUS({
  enabled: true, running: true, public_host: HOST, url: `https://${HOST}/mcp`, token_created_at: ago(600),
  tailscale: { published: true }, ...over,
});

const show = async (status, button) => {
  api.fetchRemoteMcp.mockResolvedValue(status);
  render(<RemoteMcpSettings />);
  if (button) fireEvent.click(await screen.findByRole("button", { name: button }));
};
const done = () => screen.getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))
  .filter(Boolean).map((label) => label.endsWith("(done)"));

beforeEach(() => vi.clearAllMocks());
afterEach(() => vi.restoreAllMocks());

describe("Claude Duet setup", () => {
  it("starts with nothing done, and shows the command to run", async () => {
    await show(STATUS(), "Set up");
    expect(done()).toEqual([false, false, false, false]);
    expect(screen.getByText("sudo tailscale funnel --bg 8092")).toBeInTheDocument();
    expect(screen.getByLabelText("Address")).toHaveValue(HOST);
    expect(screen.getByRole("radio", { name: /Add tasks/ })).toBeChecked();
  });

  it("warns before the command replaces what is published now", async () => {
    await show(STATUS({ tailscale: { in_the_way: "http://127.0.0.1:3000" } }), "Set up");
    expect(screen.getByText("http://127.0.0.1:3000")).toBeInTheDocument();
    expect(screen.getByText(/replaces that/)).toBeInTheDocument();
  });

  it("says what is missing without Tailscale", async () => {
    await show(STATUS({ tailscale: { installed: false, host: "" } }), "Set up");
    expect(screen.getByRole("link", { name: "Get Tailscale" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Turn on" })).toBeDisabled();
  });

  it("turns it on with the chosen level", async () => {
    api.setRemoteMcp.mockResolvedValue(ON({ tier: "act", token_created_at: null }));
    await show(STATUS({ tailscale: { published: true } }), "Set up");
    fireEvent.click(screen.getByRole("radio", { name: /Talk to agents/ }));
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    await waitFor(() => expect(done()).toEqual([true, true, false, false]));
    expect(api.setRemoteMcp).toHaveBeenCalledWith({ enabled: true, public_host: HOST, tier: "act" });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("shows an error of the server", async () => {
    api.setRemoteMcp.mockRejectedValue(new Error("Saved. Restart Xylocopa to apply it."));
    await show(STATUS(), "Set up");
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Restart Xylocopa");
  });

  it("shows a new token until the steps are closed", async () => {
    api.createRemoteMcpToken.mockResolvedValue({ token: "xyr_abc" });
    await show(ON({ token_created_at: null }), "Continue");
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByText("xyr_abc")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.queryByText("xyr_abc")).toBeNull();
  });

  it("asks before it replaces a token", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await show(ON(), "Continue");
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    expect(confirm).toHaveBeenCalledOnce();
    expect(api.createRemoteMcpToken).not.toHaveBeenCalled();
  });

  it("is connected once Claude used the current token", async () => {
    await show(ON({ last_used_at: ago(30), tier: "act" }), "Settings");
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(done()).toEqual([true, true, true, true]);
  });

  it("isn't connected if the last use was with an older token, and says if the new one is wrong", async () => {
    await show(ON({ last_used_at: ago(900), last_refused_at: ago(30) }), "Continue");
    expect(done()).toEqual([true, true, true, false]);
    expect(screen.getByText(/with a wrong token/)).toBeInTheDocument();
  });

  it("tells off, and on but not running, apart", async () => {
    await show(STATUS({ token_created_at: ago(900), tailscale: { published: true } }), "Open");
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(screen.getByText("sudo tailscale funnel --https=443 off")).toBeInTheDocument();
  });

  it("notices that the process is down", async () => {
    await show(ON({ running: false, last_used_at: ago(30) }));
    expect(await screen.findByText("Not running")).toBeInTheDocument();
  });

  it("turns off after a question", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    api.setRemoteMcp.mockResolvedValue(STATUS({ token_created_at: ago(600) }));
    await show(ON({ last_used_at: ago(30) }), "Settings");
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    expect(await screen.findByText("Off")).toBeInTheDocument();
    expect(api.setRemoteMcp).toHaveBeenCalledWith({ enabled: false });
  });
});
