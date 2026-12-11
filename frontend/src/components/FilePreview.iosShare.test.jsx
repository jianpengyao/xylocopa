import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("../lib/api", async (importOriginal) => ({
  ...(await importOriginal()),
  authedFetch: vi.fn(),
  filesExistsBatch: vi.fn(),
}));

import { authedFetch, filesExistsBatch } from "../lib/api";
import { closeFileShare } from "../lib/fileShare";
import FileAttachments from "./FilePreview";
import { FileShareHost } from "./FileShareSheet";
import { ToastProvider } from "../contexts/ToastContext";

const IPAD_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15";

const PDF_ATT = {
  path: "qual_slides/render/qual_slides.pdf",
  resolvedUrl: "/api/files/paper-writing/qual_slides/render/qual_slides.pdf",
  type: "doc",
  ext: "pdf",
};

function renderChat(attachments) {
  return render(
    <ToastProvider>
      <FileAttachments attachments={attachments} />
      <FileShareHost />
    </ToastProvider>,
  );
}

// In the iPhone / iPad home-screen app, following a file link strands the
// app on the file with no way back (WebKit bug 290847, lib/fileShare.js).
describe("FileAttachments in the iPhone / iPad home-screen app", () => {
  beforeEach(() => {
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue(IPAD_UA);
    Object.defineProperty(navigator, "maxTouchPoints", { value: 5, configurable: true });
    Object.defineProperty(navigator, "standalone", { value: true, configurable: true });
    filesExistsBatch.mockReset();
    filesExistsBatch.mockImplementation(async (items) => ({ results: items.map(() => ({ exists: true })) }));
    authedFetch.mockReset();
    authedFetch.mockImplementation(() => new Promise(() => {}));
  });

  afterEach(() => {
    act(() => closeFileShare());
    vi.restoreAllMocks();
    delete navigator.maxTouchPoints;
    delete navigator.standalone;
  });

  it("opens the share sheet from the download button instead of following the link", async () => {
    renderChat([PDF_ATT]);
    const link = await screen.findByTitle("Share / open in another app");
    expect(link.tagName).toBe("A");

    // fireEvent returns false when the handler called preventDefault.
    expect(fireEvent.click(link)).toBe(false);
    expect(await screen.findByRole("dialog", { name: "Share qual_slides.pdf" })).toBeInTheDocument();
    expect(authedFetch).toHaveBeenCalledWith(PDF_ATT.resolvedUrl, expect.anything());
  });

  it("offers the PDF to another app instead of a new tab, without fetching it as text", async () => {
    renderChat([PDF_ATT]);
    fireEvent.click(await screen.findByText("qual_slides.pdf"));

    const open = await screen.findByText("Open PDF in another app");
    expect(authedFetch).not.toHaveBeenCalled();
    expect(fireEvent.click(open)).toBe(false);
    await screen.findByRole("dialog", { name: "Share qual_slides.pdf" });
  });
});

describe("FileAttachments in a browser", () => {
  beforeEach(() => {
    filesExistsBatch.mockReset();
    filesExistsBatch.mockImplementation(async (items) => ({ results: items.map(() => ({ exists: true })) }));
    authedFetch.mockReset();
  });

  it("keeps the plain download link and the new-tab PDF link", async () => {
    renderChat([PDF_ATT]);
    const link = await screen.findByTitle("Download file");
    expect(link).toHaveAttribute("download", "qual_slides.pdf");
    expect(link).toHaveAttribute("href", `${PDF_ATT.resolvedUrl}?download=1`);

    fireEvent.click(screen.getByText("qual_slides.pdf"));
    const open = await screen.findByText("Open PDF in new tab");
    expect(open).toHaveAttribute("target", "_blank");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});
