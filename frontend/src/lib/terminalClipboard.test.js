import { describe, it, expect, vi, afterEach } from "vitest";
import { MAX_OSC52_CHARS, bufferText, parseOsc52, writeClipboard } from "./terminalClipboard";

const b64 = (text) => btoa(String.fromCharCode(...new TextEncoder().encode(text)));

describe("parseOsc52", () => {
  const url = "https://claude.ai/oauth/authorize?code=true&client_id=abc";

  it("decodes the clipboard selection", () => {
    expect(parseOsc52(`c;${b64(url)}`)).toBe(url);
  });

  // tmux forwards `load-buffer -w` copies with an empty selection.
  it("decodes tmux's empty-selection form", () => {
    expect(parseOsc52(`;${b64(url)}`)).toBe(url);
  });

  it("decodes UTF-8", () => {
    expect(parseOsc52(`c;${b64("复制登录链接 ✓")}`)).toBe("复制登录链接 ✓");
  });

  it("never answers a clipboard query", () => {
    expect(parseOsc52("c;?")).toBeNull();
  });

  it("ignores empty, malformed and oversized payloads", () => {
    expect(parseOsc52("c;")).toBeNull();
    expect(parseOsc52("no-separator")).toBeNull();
    expect(parseOsc52("c;%%%not base64%%%")).toBeNull();
    expect(parseOsc52(`c;${"A".repeat(MAX_OSC52_CHARS * 2 + 4)}`)).toBeNull();
    expect(parseOsc52(undefined)).toBeNull();
  });
});

describe("bufferText", () => {
  const buffer = (rows) => ({
    length: rows.length,
    getLine: (i) => ({
      isWrapped: rows[i].wrapped || false,
      translateToString: (trim) => (trim ? rows[i].text.replace(/\s+$/, "") : rows[i].text),
    }),
  });

  it("joins soft-wrapped rows and drops trailing blanks", () => {
    const text = bufferText(buffer([
      { text: "$ claude /login    " },
      { text: "https://claude.ai/oauth/auth" },
      { text: "orize?code=true   ", wrapped: true },
      { text: "Paste code here > " },
      { text: "                  " },
      { text: "" },
    ]));
    expect(text).toBe("$ claude /login\nhttps://claude.ai/oauth/authorize?code=true\nPaste code here >");
  });

  // A tmux screen: output at the top, blank rows, the status line at the bottom.
  it("collapses blank runs so the output stays next to the status line", () => {
    const text = bufferText(buffer([
      { text: "" },
      { text: "$ echo hi" },
      { text: "hi" },
      { text: "" },
      { text: "   " },
      { text: "" },
      { text: "[xylocopa-0:bash*      16:16 11-Dec-26" },
    ]));
    expect(text).toBe("$ echo hi\nhi\n\n[xylocopa-0:bash*      16:16 11-Dec-26");
  });
});

describe("writeClipboard", () => {
  afterEach(() => {
    delete navigator.clipboard;
  });

  it("uses the async clipboard API", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await writeClipboard("hello");
    expect(writeText).toHaveBeenCalledWith("hello");
  });

  it("passes on a refusal (iOS outside a tap)", async () => {
    const refused = Object.assign(new Error("not allowed"), { name: "NotAllowedError" });
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: () => Promise.reject(refused) },
      configurable: true,
    });
    await expect(writeClipboard("hello")).rejects.toBe(refused);
  });

  it("falls back to execCommand without the async API", async () => {
    document.execCommand = vi.fn(() => true);
    try {
      await writeClipboard("hello");
      expect(document.execCommand).toHaveBeenCalledWith("copy");
    } finally {
      delete document.execCommand;
    }
  });
});
