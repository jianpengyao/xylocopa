import { describe, it, expect, vi, afterEach } from "vitest";
import {
  closeFileShare,
  isIOSDevice,
  isIOSWebApp,
  shareFile,
  subscribeFileShare,
} from "./fileShare";

const UA = {
  iphone: "Mozilla/5.0 (iPhone; CPU iPhone OS 27_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1",
  // iPadOS (and an iPhone in "Request Desktop Website") report a Mac UA.
  ipadDesktop: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15",
  android: "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36",
};

function device(ua, { touchPoints = 0, standalone = false } = {}) {
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(ua);
  Object.defineProperty(navigator, "maxTouchPoints", { value: touchPoints, configurable: true });
  Object.defineProperty(navigator, "standalone", { value: standalone, configurable: true });
}

afterEach(() => {
  vi.restoreAllMocks();
  delete navigator.maxTouchPoints;
  delete navigator.standalone;
  closeFileShare();
});

describe("isIOSDevice", () => {
  it("recognises an iPhone", () => {
    device(UA.iphone, { touchPoints: 5 });
    expect(isIOSDevice()).toBe(true);
  });

  it("recognises an iPad that reports a Mac User-Agent by its touch points", () => {
    device(UA.ipadDesktop, { touchPoints: 5 });
    expect(isIOSDevice()).toBe(true);
  });

  it("does not take a Mac for an iPad", () => {
    device(UA.ipadDesktop, { touchPoints: 0 });
    expect(isIOSDevice()).toBe(false);
  });

  it("does not take Android for iOS", () => {
    device(UA.android, { touchPoints: 5 });
    expect(isIOSDevice()).toBe(false);
  });
});

describe("isIOSWebApp", () => {
  it("is true only for the home-screen app, not a Safari tab", () => {
    device(UA.ipadDesktop, { touchPoints: 5, standalone: false });
    expect(isIOSWebApp()).toBe(false);
    device(UA.ipadDesktop, { touchPoints: 5, standalone: true });
    expect(isIOSWebApp()).toBe(true);
  });

  it("detects standalone through display-mode when navigator.standalone is absent", () => {
    device(UA.iphone, { touchPoints: 5 });
    delete navigator.standalone;
    window.matchMedia = vi.fn((q) => ({ matches: q === "(display-mode: standalone)" }));
    try {
      expect(isIOSWebApp()).toBe(true);
    } finally {
      delete window.matchMedia;
    }
  });

  it("is false for an installed Android app", () => {
    device(UA.android, { touchPoints: 5, standalone: true });
    expect(isIOSWebApp()).toBe(false);
  });
});

describe("shareFile", () => {
  it("returns false when no host is mounted", () => {
    expect(shareFile("/api/files/p/a.pdf", "a.pdf")).toBe(false);
  });

  it("hands the request to the host, naming the file from the URL when no name is given", () => {
    const seen = [];
    const unsubscribe = subscribeFileShare((r) => seen.push(r));
    expect(seen).toEqual([null]);

    expect(shareFile("/api/files/p/My%20Slides.pdf?token=t.k&_v=1", undefined)).toBe(true);
    expect(seen.at(-1)).toMatchObject({ url: "/api/files/p/My%20Slides.pdf?token=t.k&_v=1", filename: "My Slides.pdf" });

    shareFile("/api/files/p/b.png", "b.png");
    expect(seen.at(-1).filename).toBe("b.png");
    expect(seen.at(-1).id).toBeGreaterThan(seen.at(-2).id);

    closeFileShare();
    expect(seen.at(-1)).toBeNull();

    unsubscribe();
    expect(shareFile("/api/files/p/a.pdf", "a.pdf")).toBe(false);
  });
});
