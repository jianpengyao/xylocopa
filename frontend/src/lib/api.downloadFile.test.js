import { describe, it, expect, vi, afterEach } from "vitest";
import { downloadFile } from "./api";
import { closeFileShare, subscribeFileShare } from "./fileShare";

const IPAD_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/27.2 Safari/605.1.15";

function iosWebApp() {
  vi.spyOn(navigator, "userAgent", "get").mockReturnValue(IPAD_UA);
  Object.defineProperty(navigator, "maxTouchPoints", { value: 5, configurable: true });
  Object.defineProperty(navigator, "standalone", { value: true, configurable: true });
}

function spyAnchorClicks() {
  const clicks = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function click() {
    clicks.push({ href: this.getAttribute("href"), download: this.getAttribute("download") });
  });
  return clicks;
}

afterEach(() => {
  vi.restoreAllMocks();
  delete navigator.maxTouchPoints;
  delete navigator.standalone;
  closeFileShare();
});

describe("downloadFile", () => {
  it("clicks an <a download> with ?download=1 in a browser", () => {
    const clicks = spyAnchorClicks();
    downloadFile("/api/files/p/a.pdf?token=t", "a.pdf");
    expect(clicks).toEqual([{ href: "/api/files/p/a.pdf?token=t&download=1", download: "a.pdf" }]);
  });

  // WebKit bug 290847: following that link strands the home-screen app on
  // the file, with no way back.
  it("opens the share sheet instead in the iPhone / iPad home-screen app", () => {
    iosWebApp();
    const clicks = spyAnchorClicks();
    const requests = [];
    const unsubscribe = subscribeFileShare((r) => requests.push(r));
    try {
      downloadFile("/api/files/p/a.pdf?token=t", "a.pdf");
    } finally {
      unsubscribe();
    }
    expect(clicks).toEqual([]);
    expect(requests.at(-1)).toMatchObject({ url: "/api/files/p/a.pdf?token=t", filename: "a.pdf" });
  });

  it("falls back to the plain download when no share host is mounted", () => {
    iosWebApp();
    const clicks = spyAnchorClicks();
    downloadFile("/api/files/p/a.pdf", "a.pdf");
    expect(clicks).toHaveLength(1);
  });
});
