/**
 * Clipboard helpers for the web terminal (components/TerminalOverlay.jsx).
 *
 * Programs in the terminal copy with OSC 52: ESC ] 52 ; <selection> ;
 * <base64 text> BEL. Claude Code's "c to copy" does it, and so do tmux
 * copy-mode and editors. Inside tmux, Claude Code copies with
 * `tmux load-buffer -w` plus a passthrough sequence, so one copy reaches
 * the browser twice: "52;;…" and "52;c;…" (measured with CC 2.1.346 on
 * tmux 3.2a). xterm.js ignores OSC 52 unless a handler is registered.
 */

/** Largest copy accepted from a program (decoded text, in characters). */
export const MAX_OSC52_CHARS = 1_000_000;

/**
 * Text of an OSC 52 payload ("<selection>;<base64>"), or null for a query
 * ("?"), an empty or oversized payload, or invalid base64. A query must
 * never be answered: it would let a program read the browser clipboard.
 */
export function parseOsc52(data) {
  if (typeof data !== "string") return null;
  const semi = data.indexOf(";");
  if (semi < 0) return null;
  const b64 = data.slice(semi + 1).trim();
  if (!b64 || b64 === "?" || b64.length > MAX_OSC52_CHARS * 2) return null;
  let binary;
  try {
    binary = atob(b64);
  } catch {
    return null;
  }
  const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
  const text = new TextDecoder("utf-8").decode(bytes);
  return text && text.length <= MAX_OSC52_CHARS ? text : null;
}

// execCommand("copy") on a selected, off-screen textarea. Works only inside
// a user gesture; the fallback when navigator.clipboard is missing.
function legacyCopy(text) {
  if (typeof document === "undefined" || typeof document.execCommand !== "function") return false;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-1000px";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  try {
    ta.select();
    ta.setSelectionRange(0, text.length);
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    ta.remove();
  }
}

/** Put `text` on the clipboard. iOS rejects this outside a user gesture. */
export function writeClipboard(text) {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      return navigator.clipboard.writeText(text);
    } catch (err) {
      return Promise.reject(err);
    }
  }
  return legacyCopy(text) ? Promise.resolve() : Promise.reject(new Error("Clipboard unavailable"));
}

/**
 * Plain text of an xterm.js buffer (`term.buffer.active`): soft-wrapped
 * rows joined back into one line, runs of blank rows collapsed to one, and
 * blanks dropped at both ends. A tmux screen is mostly blank rows between
 * the output and the status line; collapsing them keeps the newest output
 * in view when the text is shown scrolled to the bottom.
 */
export function bufferText(buffer) {
  const lines = [];
  for (let i = 0; i < buffer.length; i++) {
    const line = buffer.getLine(i);
    if (!line) continue;
    const text = line.translateToString(false);
    if (line.isWrapped && lines.length) lines[lines.length - 1] += text;
    else lines.push(text);
  }
  const out = [];
  for (const raw of lines) {
    const l = raw.replace(/\s+$/, "");
    if (!l && (!out.length || !out[out.length - 1])) continue;
    out.push(l);
  }
  while (out.length && !out[out.length - 1]) out.pop();
  return out.join("\n");
}
