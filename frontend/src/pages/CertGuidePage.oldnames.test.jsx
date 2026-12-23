import { it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import CertGuidePage from "./CertGuidePage";

// An installation that had another name before keeps its certificate. The names stand here
// as they are in it: a rename must not touch this file.

afterEach(() => { vi.unstubAllGlobals(); });

it("a new certificate covers the addresses with the old names, and the guide names the old certificate", async () => {
  const fetch = vi.fn(async () => new Response("{}"));
  vi.stubGlobal("fetch", fetch);
  render(<CertGuidePage />);
  expect(screen.getByText(/turn on "mkcert".* or "xylocopa"/)).toBeInTheDocument();
  fireEvent.change(screen.getAllByRole("textbox")[0], { target: { value: "100.64.0.10" } });
  fireEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledWith("/api/cert/regenerate", expect.anything()));
  const { body } = fetch.mock.calls.find(([url]) => url === "/api/cert/regenerate")[1];
  expect(JSON.parse(body).dns).toEqual(expect.arrayContaining(["xylocopa", "agenthive", "localhost"]));
});
