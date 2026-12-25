import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";

vi.mock("../lib/api", async (importOriginal) => ({ ...(await importOriginal()), filesExistsBatch: vi.fn() }));

import { filesExistsBatch } from "../lib/api";
import { extractFileAttachments } from "../lib/formatters";
import FileAttachments from "./FilePreview";
import { ToastProvider } from "../contexts/ToastContext";

let answer;
beforeEach(() => filesExistsBatch.mockReset().mockReturnValue(new Promise((resolve) => { answer = resolve; })));

const open = (text) => render(<ToastProvider><FileAttachments attachments={extractFileAttachments(text, "shop", "AGENT")} /></ToastProvider>);
const pictures = () => screen.queryAllByRole("img").map((img) => img.getAttribute("src").replace("/api/thumbs/shop/", ""));
const says = (...files) => act(async () => answer({ results: files.map((file) => ({ exists: !!file, size: 1, mtime: 1, file })) }));

// The server is asked for each way to write a file, in alphabetical order of the addresses.
describe("the cards of a message", () => {
  it("show a file once that is written in two ways", async () => {
    open("Saved plots/a.png, that is /home/x/shop/plots/a.png");
    expect(pictures()).toEqual(["plots/a.png"]);
    await says("/disk/plots/a.png", "/disk/plots/a.png");
    expect(filesExistsBatch.mock.calls[0][0].map((i) => i.path)).toEqual(["home/x/shop/plots/a.png", "plots/a.png"]);
    expect(pictures()).toHaveLength(1);
  });

  it("show both files if they only end the same", async () => {
    open("old/plots/a.png is worse than plots/a.png");
    await says("/disk/old/plots/a.png", "/disk/plots/a.png");
    expect(pictures().map((src) => src.split("?")[0])).toEqual(["old/plots/a.png", "plots/a.png"]);
  });

  it("show the one that is there", async () => {
    open("Saved plots/a.png, that is /home/x/shop/runs/7/plots/a.png");
    await says("/disk/runs/7/plots/a.png", null);
    expect(pictures().map((src) => src.split("?")[0])).toEqual(["home/x/shop/runs/7/plots/a.png"]);
    expect(screen.queryByText("missing")).toBeNull();
  });
});
