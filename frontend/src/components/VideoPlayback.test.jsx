import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, act, cleanup } from "@testing-library/react";

vi.mock("../lib/api", async (importOriginal) => ({
  ...(await importOriginal()),
  filesExistsBatch: vi.fn(async (items) => ({ results: items.map(() => ({ exists: true })) })),
  fetchProjectTree: vi.fn(async () => ({ tree: [] })),
}));

import ImageLightbox from "./ImageLightbox";
import ProjectBrowserModal from "./ProjectBrowserModal";

// A 4K film was converted before the phone got to see it: a minute and a half of
// waiting, for a film that the phone plays as it is. So the phone is asked first.
const HINT = "Converting it for this device. This can take a minute.";
const film = (src) => ({ type: "video", src, thumbSrc: "/api/thumbs/proj/film.mp4", filename: "film.mp4" });

async function open(...srcs) {
  await act(async () => { render(<ImageLightbox media={srcs.map(film)} initialIndex={0} onClose={() => {}} />); });
}
const player = () => document.querySelector("video");
const address = () => player().getAttribute("src");
function refuse(code, message = "") {
  Object.defineProperty(player(), "error", { value: { code, message }, configurable: true });
  fireEvent.error(player());
}

// The page's requests for the copy: `answer` is for the last one, `lose` its connection.
let answer, lose;
const wait = (ms) => act(() => vi.advanceTimersByTimeAsync(ms));
beforeEach(() => {
  localStorage.clear();
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.stubGlobal("fetch", vi.fn((_address, { signal }) => new Promise((resolve, reject) => {
    answer = (status) => act(async () => { resolve({ status }); });
    lose = () => act(async () => { reject(new TypeError("Load failed")); });
    signal.addEventListener("abort", () => reject(signal.reason));
  })));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a video in the lightbox", () => {
  it("goes to the device as it is", async () => {
    await open("/api/files/proj/film.mp4");
    expect(address()).toBe("/api/files/proj/film.mp4?convert=0");
    expect(screen.queryByText(HINT)).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([[3, "decode"], [4, "source not supported"]])("is converted once the device can't play it (error %i, %s)", async (code) => {
    await open("/api/files/proj/film.mp4?token=m.a");
    expect(address()).toBe("/api/files/proj/film.mp4?token=m.a&convert=0");
    for (let taps = 0; taps < 2; taps++) refuse(code, "The operation is not supported.");
    expect(fetch.mock.calls.map(([a]) => a)).toEqual(["/api/files/proj/film.mp4?token=m.a&convert=1"]);
    expect(screen.getByRole("status")).toHaveTextContent(HINT);
    expect(screen.queryByText("The operation is not supported.")).toBeNull();

    await answer(206);
    expect(address()).toBe("/api/files/proj/film.mp4?token=m.a&convert=1");
    expect(screen.queryByText(HINT)).toBeNull();
  });

  it("asks for the copy until it is there, and no request takes long", async () => {
    vi.useFakeTimers();
    await open("/api/files/proj/film.mp4");
    refuse(4);
    const signal = (n) => fetch.mock.calls[n][1].signal;
    await wait(19_000);
    expect(signal(0).aborted).toBe(false);
    await wait(1_000);
    expect(signal(0).aborted).toBe(true);
    await wait(2_000);
    expect(fetch).toHaveBeenCalledTimes(2);
    await lose(); // the screen was locked
    await wait(2_000);
    expect(fetch).toHaveBeenCalledTimes(3);
    await answer(502); // Tidier restarts
    await wait(2_000);
    expect(fetch).toHaveBeenCalledTimes(4);
    expect(screen.getByRole("status")).toHaveTextContent(HINT);
    expect(address()).toBe("/api/files/proj/film.mp4?convert=0");

    await answer(206);
    expect(address()).toBe("/api/files/proj/film.mp4?convert=1");
    await wait(60_000);
    expect(fetch).toHaveBeenCalledTimes(4);
  });

  it("asks no more once it is closed", async () => {
    vi.useFakeTimers();
    await open("/api/files/proj/film.mp4");
    refuse(4);
    cleanup();
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    await wait(60_000);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("doesn't ask forever", async () => {
    vi.useFakeTimers();
    await open("/api/files/proj/film.mp4");
    refuse(4);
    for (let i = 0; i < 60; i++) {
      await lose();
      await wait(2_000);
    }
    expect(fetch).toHaveBeenCalledTimes(60);
    expect(address()).toBe("/api/files/proj/film.mp4?convert=1"); // and now the player says what is wrong
  });

  it("says why, if the copy doesn't play either", async () => {
    await open("/api/files/proj/film.mp4");
    refuse(4, "The operation is not supported.");
    await answer(206);
    refuse(4, "The operation is not supported.");
    expect(address()).toBe("/api/files/proj/film.mp4?convert=1");
    expect(screen.getByText("The operation is not supported.")).toBeInTheDocument();
    expect(screen.queryByText(HINT)).toBeNull();
  });

  it("isn't converted because the network is gone", async () => {
    await open("/api/files/proj/film.mp4");
    refuse(2, "The network connection was lost.");
    expect(address()).toBe("/api/files/proj/film.mp4?convert=0");
    expect(screen.getByText("The network connection was lost.")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each(["/api/files/proj/film.webm", "/api/uploads/film.mp4", "https://example.com/film.mp4"])("the server converts no %s", async (src) => {
    await open(src);
    expect(address()).toBe(src);
    refuse(4, "The operation is not supported.");
    expect(address()).toBe(src);
    expect(screen.getByText("The operation is not supported.")).toBeInTheDocument();
  });

  it("remembers it for this video only", async () => {
    await open("/api/files/proj/film.mp4", "/api/files/proj/other.mp4");
    refuse(4);
    await answer(206);
    expect(address()).toBe("/api/files/proj/film.mp4?convert=1");
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(address()).toBe("/api/files/proj/other.mp4?convert=0");
    expect(screen.queryByText(HINT)).toBeNull();
  });
});

it("a video in the files of a project does the same", async () => {
  await act(async () => {
    render(<ProjectBrowserModal project="proj" initialFile={{ name: "film.mp4", path: "out/film.mp4", type: "file" }} onClose={() => {}} />);
  });
  expect(address()).toBe("/api/files/proj/out/film.mp4?convert=0");
  refuse(4);
  expect(screen.getByRole("status")).toHaveTextContent(HINT);
  await answer(206);
  expect(address()).toBe("/api/files/proj/out/film.mp4?convert=1");
  expect(screen.queryByRole("status")).toBeNull();
});
