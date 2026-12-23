import { describe, it, expect } from "vitest";
import { attachmentUrl } from "./urls";
import { extractFileAttachments } from "./formatters";

// Old chats name folders after the names the app had before. The names stand here
// as they are in those chats: a rename must not touch this file.

describe("paths in old chats", () => {
  it.each([
    ["/home/x/xylocopa-projects/other/.xylocopa/uploads/a_b.png", "/api/files/other/.xylocopa/uploads/a_b.png"],
    ["/home/x/agenthive-projects/other/.agenthive/uploads/a_b.png", "/api/files/other/.agenthive/uploads/a_b.png"],
    ["/home/x/.xylocopa/uploads/a_b.png", "/api/uploads/a_b.png"],
    ["/home/x/.agenthive/uploads/a_b.png", "/api/uploads/a_b.png"],
  ])("finds the file %s", (path, url) => {
    expect(attachmentUrl(path)).toBe(url);
    expect(extractFileAttachments(`[Attached file: ${path}]`, "mine", "USER")[0].resolvedUrl).toBe(url);
    expect(extractFileAttachments(`Look at ${path}`, "mine", "AGENT")[0].resolvedUrl).toBe(url);
  });

  it.each(["xylocopa", "agenthive"])("finds a file of another project in %s-projects", (name) => {
    const [file] = extractFileAttachments(`Saved /home/x/${name}-projects/other/out/plot.png`, "mine", "AGENT");
    expect(file.resolvedUrl).toBe("/api/files/other/out/plot.png");
  });
});
