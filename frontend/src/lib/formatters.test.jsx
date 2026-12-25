import { describe, it, expect, vi } from "vitest";
import { extractFileAttachments, oncePerFile, relativeTime } from "./formatters";

const PROJECT = "crowd-nav";

describe("relativeTime", () => {
  it("returns empty string for falsy input", () => {
    expect(relativeTime(null)).toBe("");
    expect(relativeTime("")).toBe("");
    expect(relativeTime(undefined)).toBe("");
  });

  it("treats timezone-naive ISO strings as UTC", () => {
    // 60 seconds ago in UTC, without Z suffix (as our backend returns)
    const now = new Date();
    const sixtySecsAgo = new Date(now.getTime() - 60_000);
    const naive = sixtySecsAgo.toISOString().replace("Z", "");
    const result = relativeTime(naive);
    expect(result).toBe("1m ago");
  });

  it("handles ISO strings with Z suffix", () => {
    const now = new Date();
    const twoMinAgo = new Date(now.getTime() - 120_000);
    expect(relativeTime(twoMinAgo.toISOString())).toBe("2m ago");
  });

  it("handles ISO strings with +00:00 offset", () => {
    const now = new Date();
    const fiveMinAgo = new Date(now.getTime() - 300_000);
    const withOffset = fiveMinAgo.toISOString().replace("Z", "+00:00");
    expect(relativeTime(withOffset)).toBe("5m ago");
  });

  it("shows seconds for < 60s", () => {
    const now = new Date();
    const tenSecsAgo = new Date(now.getTime() - 10_000);
    expect(relativeTime(tenSecsAgo.toISOString())).toBe("10s ago");
  });

  it("shows hours for >= 60m", () => {
    const now = new Date();
    const twoHrsAgo = new Date(now.getTime() - 7_200_000);
    expect(relativeTime(twoHrsAgo.toISOString())).toBe("2h ago");
  });

  it("shows days for >= 24h", () => {
    const now = new Date();
    const threeDaysAgo = new Date(now.getTime() - 259_200_000);
    expect(relativeTime(threeDaysAgo.toISOString())).toBe("3d ago");
  });

  it("calls a moment that the clock of the server is ahead now, not the future", () => {
    expect(relativeTime(new Date(Date.now() + 600).toISOString())).toBe("0s ago");
    expect(relativeTime(new Date(Date.now() + 90_000).toISOString())).toMatch(/^in \d+(s|m)$/);
  });
});

describe("extractFileAttachments", () => {
  it("returns empty array for null/empty text", () => {
    expect(extractFileAttachments(null, PROJECT)).toEqual([]);
    expect(extractFileAttachments("", PROJECT)).toEqual([]);
  });

  it("returns empty array when no file paths present", () => {
    expect(extractFileAttachments("Hello world, no files here.", PROJECT)).toEqual([]);
  });

  // --- Markdown image syntax ---

  it("detects markdown image syntax for images", () => {
    const text = "Check this out: ![screenshot](output/result.png)";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({
      path: "output/result.png",
      resolvedUrl: "/api/files/crowd-nav/output/result.png",
      type: "image",
      ext: "png",
    });
  });

  it("detects markdown image syntax for video", () => {
    const text = "Here's the recording: ![demo](videos/demo.mp4)";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("video");
    expect(result[0].ext).toBe("mp4");
  });

  it("detects markdown image syntax for csv", () => {
    const text = "Results: ![data](results/metrics.csv)";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("csv");
  });

  // --- Backtick-wrapped paths ---

  it("detects backtick-wrapped paths", () => {
    const text = "I saved the plot to `output/chart.png` for you.";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("output/chart.png");
    expect(result[0].type).toBe("image");
  });

  it("detects backtick-wrapped video path", () => {
    const text = "Video at `recordings/test.webm`";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("video");
    expect(result[0].ext).toBe("webm");
  });

  it("ignores backtick paths without slash (bare filenames)", () => {
    // The backtick regex requires a / in the path
    const text = "File is `image.png`";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toEqual([]);
  });

  // --- Bare paths ---

  it("detects bare paths containing /", () => {
    const text = "Output saved to results/figure.jpg in the project.";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("results/figure.jpg");
    expect(result[0].type).toBe("image");
  });

  it("detects bare path at start of line", () => {
    const text = "data/output.csv has the results.";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("csv");
  });

  it("detects bare LaTeX source paths (.tex)", () => {
    const text = "/home/user/tidier-projects/random-things/proposal_v2.tex\n\nbody";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("doc");
    expect(result[0].ext).toBe("tex");
  });

  it("detects archive paths (.zip) as downloadable generic files", () => {
    const text = "/home/user/tidier-projects/random-things/final-report.zip\n\nbody";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].type).toBe("file");
    expect(result[0].ext).toBe("zip");
  });

  it("detects backtick-wrapped tarball paths (.tar.gz)", () => {
    const text = "Packaged everything into `dist/release.tar.gz` for you.";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("dist/release.tar.gz");
    expect(result[0].type).toBe("file");
    expect(result[0].ext).toBe("gz");
  });

  // --- Workspace prefix stripping ---

  it("strips /projects/{project}/ prefix from absolute workspace paths", () => {
    const text = "File at `/projects/crowd-nav/output/result.png`";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("output/result.png");
    expect(result[0].resolvedUrl).toBe("/api/files/crowd-nav/output/result.png");
  });

  // --- Deduplication ---

  it("deduplicates paths mentioned multiple times", () => {
    const text = [
      "I created `output/chart.png`",
      "The file output/chart.png looks good.",
    ].join("\n");
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
  });

  // --- Inline images now extracted as attachments (no longer rendered inline) ---

  it("extracts full-line markdown images as attachments", () => {
    const text = "![screenshot](output/result.png)";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("output/result.png");
  });

  it("skips bare filename on its own line (already rendered by renderMarkdown)", () => {
    const text = "screenshot.png";
    const result = extractFileAttachments(text, PROJECT);
    // bare filename without / won't match any regex anyway
    expect(result).toHaveLength(0);
  });

  it("does NOT skip markdown images that are inline within other text", () => {
    const text = "Check this out: ![img](output/result.png) pretty cool.";
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(1);
    expect(result[0].path).toBe("output/result.png");
  });

  // --- Multiple file types in one message ---

  it("detects mixed file types in a single message", () => {
    const text = [
      "I generated several files:",
      "- Image: `output/plot.png`",
      "- Video: `recordings/demo.mp4`",
      "- Data: `results/data.csv`",
    ].join("\n");
    const result = extractFileAttachments(text, PROJECT);
    expect(result).toHaveLength(3);
    expect(result.map((r) => r.type)).toEqual(["image", "video", "csv"]);
  });

  // --- All supported extensions ---

  it("detects all supported image extensions", () => {
    const exts = ["png", "jpg", "jpeg", "gif", "svg", "webp"];
    for (const ext of exts) {
      const text = `File at \`output/img.${ext}\``;
      const result = extractFileAttachments(text, PROJECT);
      expect(result).toHaveLength(1);
      expect(result[0].type).toBe("image");
      expect(result[0].ext).toBe(ext);
    }
  });

  it("detects all supported video extensions", () => {
    const exts = ["mp4", "webm", "mov"];
    for (const ext of exts) {
      const text = `File at \`output/vid.${ext}\``;
      const result = extractFileAttachments(text, PROJECT);
      expect(result).toHaveLength(1);
      expect(result[0].type).toBe("video");
      expect(result[0].ext).toBe(ext);
    }
  });

  // --- HTTP URLs pass through ---

  it("passes through http URLs without resolving", () => {
    const text = "Image at ![img](https://example.com/photo.jpg)";
    const result = extractFileAttachments(text, PROJECT);
    // full-line check: this is inline, not full-line, so not skipped
    expect(result).toHaveLength(1);
    expect(result[0].resolvedUrl).toBe("https://example.com/photo.jpg");
  });
});

describe("the address of a file", () => {
  const address = (text, project = "shop") => extractFileAttachments(text, project, "AGENT").map((a) => a.resolvedUrl.replace("/api/files/", ""));

  // The server looks where the path leads. Another folder can have the name of the project, too.
  it.each([
    ["plots/loss.png", "shop/plots/loss.png"],
    ["./plots/loss.png", "shop/plots/loss.png"],
    ["shop/plots/loss.png", "shop/shop/plots/loss.png"],
    ["/home/x/shop/plots/loss.png", "shop/home/x/shop/plots/loss.png"],
    ["~/shop/plots/loss.png", "shop/~/shop/plots/loss.png"],
    ["src/shop/main.py", "shop/src/shop/main.py"],
    ["/home/x/tidier-projects/other/loss.png", "other/loss.png"],
    ["/projects/shop/loss.png", "shop/loss.png"],
    ["/projects/other/loss.png", "shop/projects/other/loss.png"],
    ["/home/x/projects/shop/loss.png", "shop/home/x/projects/shop/loss.png"],
    ["~/projects/shop/loss.png", "shop/~/projects/shop/loss.png"],
    ["/api/files/other/loss.png", "other/loss.png"],
  ])("is the path as it was written: %s", (path, expected) => {
    expect(address(`See ${path}`)).toEqual([expected]);
    expect(address(`See \`${path}\``)).toEqual([expected]);
  });

  it.each([
    ["`python plot.py /home/x/shop/loss.png`", "shop/home/x/shop/loss.png"],
    ["`cp -r /home/x/a ~/shop/b.png`", "shop/~/shop/b.png"],
    ["`python plot.py --out=/home/x/shop/loss.png`", "shop/home/x/shop/loss.png"],
    ["`open \"/home/x/shop/loss.png`", "shop/home/x/shop/loss.png"],
    ["\"/home/x/shop/loss.png", "shop/home/x/shop/loss.png"],
    ["file:///home/x/shop/index.html", "shop/home/x/shop/index.html"],
    ["总览：/home/x/shop/loss.png", "shop/home/x/shop/loss.png"],
    ["看看这个/home/x/shop/loss.png", "shop/home/x/shop/loss.png"],
    ["在~/shop/loss.png", "shop/~/shop/loss.png"],
  ])("is only that of the path in %s", (text, expected) => {
    expect(address(text)).toEqual([expected]);
  });

  it.each([
    ["`python \"$OUT\"/plot.py`", "shop/python%20%22%24OUT%22/plot.py"],
    ["`src/*/main.py`", "shop/src/*/main.py"],
    ["runs/scene_<name>/loss.png", "shop/runs/scene_%3Cname%3E/loss.png"],
    ["`My Project (copy)/loss.png`", "shop/My%20Project%20(copy)/loss.png"],
    ["图片/data/loss.png", "shop/%E5%9B%BE%E7%89%87/data/loss.png"],
  ])("isn't cut where no whole path begins: %s", (text, expected) => {
    expect(address(text)).toEqual([expected]);
  });
});

describe("a file that is written in several ways", () => {
  const files = (text) => extractFileAttachments(text, "shop", "AGENT");
  const shown = (text, found) => oncePerFile(files(text), (a) => found && { exists: !!found[a.originalPath], file: found[a.originalPath] || null }).map((a) => a.originalPath);
  const TWO_WAYS = "Saved plots/loss.png\n/home/x/shop/plots/loss.png\n~/shop/plots/loss.png";

  it("is shown once, also before the server has answered", () => {
    expect(files(TWO_WAYS)).toHaveLength(3);
    expect(shown(TWO_WAYS)).toEqual(["plots/loss.png"]);
    const file = "/disk/shop/plots/loss.png";
    expect(shown(TWO_WAYS, { "plots/loss.png": file, "/home/x/shop/plots/loss.png": file, "~/shop/plots/loss.png": file })).toEqual(["plots/loss.png"]);
  });

  it("is shown as the one that is there", () => {
    expect(shown(TWO_WAYS, { "~/shop/plots/loss.png": "/disk/shop/plots/loss.png" })).toEqual(["~/shop/plots/loss.png"]);
    expect(shown(TWO_WAYS, {})).toEqual(["plots/loss.png"]);
  });

  it("isn't another file with the same end", () => {
    const text = "old/plots/loss.png is worse than plots/loss.png and a/xloss.png than a/loss.png";
    expect(shown(text, { "old/plots/loss.png": "/shop/old/plots/loss.png", "plots/loss.png": "/shop/plots/loss.png", "a/xloss.png": "/1", "a/loss.png": "/2" }))
      .toEqual(["old/plots/loss.png", "plots/loss.png", "a/xloss.png", "a/loss.png"]);
    expect(shown("a/xloss.png a/loss.png")).toHaveLength(2);
  });

  it("is shown once if two links lead to it", () => {
    expect(shown("runs/latest/loss.png runs/7/loss.png", { "runs/latest/loss.png": "/shop/runs/7/loss.png", "runs/7/loss.png": "/shop/runs/7/loss.png" })).toEqual(["runs/latest/loss.png"]);
  });
});
