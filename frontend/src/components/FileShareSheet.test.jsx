import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../lib/api", async (importOriginal) => ({
  ...(await importOriginal()),
  authedFetch: vi.fn(),
}));

import { authedFetch } from "../lib/api";
import { MAX_SHARE_BYTES, closeFileShare, shareFile } from "../lib/fileShare";
import { FileShareHost } from "./FileShareSheet";

const PDF = new Uint8Array([0x25, 0x50, 0x44, 0x46]); // "%PDF"
const SHARE_BUTTON = { name: /Share \/ Open in/ };

function fileResponse(bytes = PDF, type = "application/pdf") {
  return new Response(bytes, {
    status: 200,
    headers: { "Content-Type": type, "Content-Length": String(bytes.byteLength) },
  });
}

function setNav(name, value) {
  Object.defineProperty(navigator, name, { value, configurable: true, writable: true });
}

function open(url = "/api/files/p/deck.pdf?token=t", filename = "deck.pdf") {
  render(<FileShareHost />);
  act(() => { shareFile(url, filename); });
}

const abortError = () => Object.assign(new Error("Share canceled"), { name: "AbortError" });

let share;

beforeEach(() => {
  authedFetch.mockReset();
  share = vi.fn(() => Promise.resolve());
  setNav("share", share);
  setNav("canShare", vi.fn(() => true));
  setNav("userActivation", { isActive: false });
});

afterEach(() => {
  act(() => closeFileShare());
  for (const k of ["share", "canShare", "userActivation", "clipboard"]) delete navigator[k];
});

describe("FileShareSheet", () => {
  it("opens the system share sheet on its own while the tap's activation lasts", async () => {
    setNav("userActivation", { isActive: true });
    authedFetch.mockResolvedValue(fileResponse());
    open();

    await waitFor(() => expect(share).toHaveBeenCalledTimes(1));
    const [{ files }] = share.mock.calls[0];
    expect(files).toHaveLength(1);
    expect(files[0].name).toBe("deck.pdf");
    expect(files[0].type).toBe("application/pdf");
    expect(files[0].size).toBe(PDF.byteLength);
    expect(authedFetch).toHaveBeenCalledWith("/api/files/p/deck.pdf?token=t", expect.objectContaining({ signal: expect.anything() }));
    // Shared → the sheet goes away.
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("waits for a tap once the activation has expired, and stays open when the share sheet is dismissed", async () => {
    authedFetch.mockResolvedValue(fileResponse());
    open();

    const button = await screen.findByRole("button", SHARE_BUTTON);
    expect(share).not.toHaveBeenCalled();

    share.mockImplementationOnce(() => Promise.reject(abortError()));
    fireEvent.click(button);
    // Called inside the click itself, where the tap's activation is valid.
    expect(share).toHaveBeenCalledTimes(1);
    await screen.findByRole("button", SHARE_BUTTON);
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", SHARE_BUTTON));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(share).toHaveBeenCalledTimes(2);
    expect(authedFetch).toHaveBeenCalledTimes(1);
  });

  it("shows progress while the file loads", async () => {
    let finish;
    const chunk = new Uint8Array(1024);
    const reads = [
      () => Promise.resolve({ done: false, value: chunk }),
      () => new Promise((resolve) => { finish = () => resolve({ done: false, value: chunk }); }),
      () => Promise.resolve({ done: true }),
    ];
    authedFetch.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "Content-Type": "application/pdf", "Content-Length": "2048" }),
      body: { getReader: () => ({ read: () => reads.shift()() }) },
    });
    open();

    await screen.findByText("Loading… 1.0 KB of 2.0 KB");
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "50");

    await act(async () => { finish(); });
    await screen.findByRole("button", SHARE_BUTTON);
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
  });

  it("does not load a file over the limit and offers its download link instead", async () => {
    const clipboard = { writeText: vi.fn(() => Promise.resolve()) };
    setNav("clipboard", clipboard);
    authedFetch.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "Content-Type": "video/mp4", "Content-Length": String(MAX_SHARE_BYTES + 1) }),
      body: { getReader: () => { throw new Error("must not read the body"); } },
    });
    open("/api/files/p/big.mp4?token=t", "big.mp4");

    const copy = await screen.findByRole("button", { name: /Copy link/ });
    expect(screen.getByText(/can't be shared from the app/)).toBeInTheDocument();
    fireEvent.click(copy);
    await waitFor(() => expect(clipboard.writeText).toHaveBeenCalledWith(
      `${window.location.origin}/api/files/p/big.mp4?token=t&download=1`,
    ));
    await screen.findByRole("button", { name: /Link copied/ });
    expect(share).not.toHaveBeenCalled();
  });

  it("offers the link when the device can't share the file", async () => {
    navigator.canShare.mockReturnValue(false);
    authedFetch.mockResolvedValue(fileResponse());
    open();

    await screen.findByText(/This device can't share files from the app/);
    expect(screen.getByRole("button", { name: /Copy link/ })).toBeInTheDocument();
    expect(share).not.toHaveBeenCalled();
  });

  it("shows a failed load and loads again on retry", async () => {
    authedFetch.mockResolvedValueOnce({ ok: false, status: 404, headers: new Headers() });
    authedFetch.mockResolvedValueOnce(fileResponse());
    open();

    await screen.findByText("File not found.");
    fireEvent.click(screen.getByRole("button", { name: /Try again/ }));
    await screen.findByRole("button", SHARE_BUTTON);
    expect(authedFetch).toHaveBeenCalledTimes(2);
  });

  it("never sends the session header to a third-party URL", async () => {
    const realFetch = globalThis.fetch;
    const plainFetch = vi.fn(() => Promise.resolve(fileResponse(PDF, "image/png")));
    globalThis.fetch = plainFetch;
    try {
      open("https://images.example.com/x.png", "x.png");
      await screen.findByRole("button", SHARE_BUTTON);
    } finally {
      globalThis.fetch = realFetch;
    }
    expect(authedFetch).not.toHaveBeenCalled();
    expect(plainFetch).toHaveBeenCalledTimes(1);
    const [url, opts] = plainFetch.mock.calls[0];
    expect(url).toBe("https://images.example.com/x.png");
    expect(opts.headers).toBeUndefined();
  });

  it("stops the download when closed", async () => {
    let signal;
    authedFetch.mockImplementation((url, opts) => {
      signal = opts.signal;
      return new Promise(() => {});
    });
    open();

    await waitFor(() => expect(signal).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(signal.aborted).toBe(true);
  });
});
