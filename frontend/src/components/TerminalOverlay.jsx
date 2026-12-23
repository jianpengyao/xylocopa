/**
 * TerminalOverlay — full-screen interactive terminal attached to an agent's
 * tmux session (Termius-style). Bridges xterm.js to /ws/terminal/{agentId};
 * closing the overlay only detaches the web tmux client — the session and
 * the Claude process inside it keep running. With `shell`, it attaches to
 * the shared plain shell instead (/ws/terminal-shell, tmux session
 * <slug>-shell), not tied to any agent.
 *
 * Protocol (mirrors orchestrator/routers/terminal.py):
 *   send: {type:"input", data} | {type:"resize", cols, rows}
 *   recv: binary PTY bytes | {type:"exit"} | {type:"error", message}
 *
 * Mobile: a key bar (Esc/Tab/sticky-Ctrl/arrows/Paste) covers what soft
 * keyboards lack; visualViewport resize shrinks the overlay above the keyboard.
 *
 * Clipboard: programs copy with OSC 52 (Claude Code's "c to copy", tmux
 * copy-mode), handled here (lib/terminalClipboard.js). iOS refuses a
 * clipboard write that no tap started, so such a copy waits in a bar with
 * a Copy button. "Select text" shows the screen as plain text for native
 * selection, which xterm.js lacks on touch screens.
 *
 * Paste: the Paste key and the system's paste (⌘V, the iOS menu) both go
 * through pasteText(). Until the terminal is attached (opening, re-attaching
 * after the app was in the background, or checking a socket that may have
 * died meanwhile) a paste is held, then sent once tmux has redrawn; a closed
 * socket would drop it.
 *
 * Auth: with auth on, each connect trades the session for a one-time ticket
 * (POST /api/auth/ws-ticket) and opens ?ticket=…. A 4001 close with
 * expired / revoked / idle ends the session: no retries, api.js's expiry
 * flow takes the app to /login. 4001 missing / invalid retries like a drop
 * (at most 3 times until a server frame arrives).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, Check, ClipboardCopy, ClipboardPaste, RotateCw, TextSelect, X } from "lucide-react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import { AuthError, expireSession, fetchWsTicket, getAuthToken, withTimeout } from "../lib/api";
import { WS_AUTH_CLOSE_CODE, WS_HANDSHAKE_TIMEOUT_MS, wsSessionEndReason } from "../lib/reconnect";
import { getTerminalTheme, THEME_EVENT } from "../lib/themes";
import { designPx } from "../lib/textScale";
import { useAuth } from "../contexts/AuthContext";
import { bufferText, parseOsc52, writeClipboard } from "../lib/terminalClipboard";
import { APP_SLUG } from "../lib/brand";

const SESSION_ENDED_MSG = "Session locked — sign in again";

const TERM_FONT =
  "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace";
const termFontSize = () => Math.round(designPx(window.innerWidth < 640 ? 13 : 14));

// The same copy arriving twice within this window is shown once (in tmux,
// Claude Code's copy reaches the browser as "52;;" and "52;c;").
const COPY_DEDUPE_MS = 1500;

const CLIP_TITLES = {
  copied: "Copied to clipboard",
  pending: "Copy from terminal",
  failed: "Couldn't copy — select the text below",
  pasted: "Pasted",
  "paste-held": "Waiting for the connection — the paste goes in once it's back",
  "paste-dropped": "Not connected — nothing was pasted",
  "paste-empty": "Nothing to paste — the clipboard has no text",
  "paste-failed": "Can't read the clipboard — tap Paste again, then confirm the system's Paste prompt",
};
const PASTE_STATES = new Set(["paste-held", "paste-dropped", "paste-empty", "paste-failed"]);
const PASTED_BAR_MS = 1500;
const charCount = (n) => `${n} character${n === 1 ? "" : "s"}`;

// Held input goes out once tmux's attach redraw is over: its first output,
// then this long without more (capped), then whatever xterm still has to
// parse, so the bracketed-paste mode the redraw sets is in effect.
const ATTACH_QUIET_MS = 150;
const ATTACH_SETTLE_MAX_MS = 1000;
// Back in the app with the socket still "open": it may have died without
// the browser noticing. Pastes wait for the server to answer a ping;
// no answer in time → re-attach.
const RESUME_CHECK_AFTER_MS = 1000;
const RESUME_CHECK_TIMEOUT_MS = 2500;
const BRACKET_START = "\x1b[200~";
const BRACKET_END = "\x1b[201~";

const TOUCH_DEVICE =
  typeof window !== "undefined" &&
  ("ontouchstart" in window || navigator.maxTouchPoints > 0);

const STATUS_META = {
  connecting: { color: "#d29922", label: "Connecting…" },
  connected: { color: "#3fb950", label: "Connected" },
  disconnected: { color: "#f85149", label: "Disconnected" },
  exited: { color: "#8b949e", label: "Detached" },
  error: { color: "#f85149", label: "Error" },
};

// Escape sequences for the mobile key bar
const KEYS = [
  { label: "Esc", seq: "\x1b" },
  { label: "Tab", seq: "\t" },
  { label: "Ctrl", ctrl: true },
  { label: "←", seq: "\x1b[D" },
  { label: "↓", seq: "\x1b[B" },
  { label: "↑", seq: "\x1b[A" },
  { label: "→", seq: "\x1b[C" },
  { label: "Paste", paste: true },
];

export default function TerminalOverlay({ agentId, agentName, shell = false, onClose }) {
  const { authReady, authDisabled, refresh: refreshAuth } = useAuth();
  const useTicket = authReady && !authDisabled;
  const refreshAuthRef = useRef(refreshAuth);
  refreshAuthRef.current = refreshAuth;
  const rootRef = useRef(null);
  const mountRef = useRef(null);
  const termRef = useRef(null);
  const fitRef = useRef(null);
  const wsRef = useRef(null);
  const unmountedRef = useRef(false);
  const ctrlArmedRef = useRef(false);
  // Auto-reconnect bookkeeping: tmux keeps the session alive server-side,
  // so a dropped socket (phone lock, backgrounded PWA, network blip) can
  // silently re-attach. serverEnded = clean exit/error → manual only.
  const retriesRef = useRef(0);
  const reconnectTimerRef = useRef(null);
  const pendingVisRef = useRef(false);
  const serverEndedRef = useRef(false);
  // Ticket fetch bookkeeping: the in-flight flag keeps the visibility
  // handler from starting a second connect; the generation drops the result
  // of a fetch that a newer connect (or unmount) superseded.
  const ticketInFlightRef = useRef(false);
  const connectGenRef = useRef(0);
  // Attach state of the current socket: tmux has redrawn (attached), when
  // its first output came, the settle timer, and the resume check's timer.
  const attachedRef = useRef(false);
  const firstFrameAtRef = useRef(0);
  const settleTimerRef = useRef(null);
  const probeTimerRef = useRef(null);
  const hiddenAtRef = useRef(0);
  // Input waiting for the terminal to be attached, in order:
  // {paste, chars} (a paste, unbracketed) or {data} (anything typed after it).
  const heldRef = useRef([]);
  // Set while pasteText() runs term.paste(): where the input it makes goes.
  const pasteRouteRef = useRef(null);
  const [status, setStatus] = useState("connecting");
  const [errMsg, setErrMsg] = useState("");
  const [ctrlArmed, setCtrlArmed] = useState(false);
  // xterm theme follows the app palette; hot-swapped if it changes while open.
  const [termTheme, setTermTheme] = useState(getTerminalTheme);
  // Clipboard bar: {text, state: copied | pending | failed | paste-failed}.
  const [clip, setClip] = useState(null);
  const clipTimerRef = useRef(null);
  const lastCopyRef = useRef({ text: "", at: 0 });
  // "Select text" view: the screen as plain text, or null when closed.
  const [selectText, setSelectText] = useState(null);
  const selectRef = useRef(null);

  useEffect(() => {
    const onThemeChange = () => {
      const next = getTerminalTheme();
      setTermTheme(next);
      if (termRef.current) termRef.current.options.theme = next;
    };
    window.addEventListener(THEME_EVENT, onThemeChange);
    return () => window.removeEventListener(THEME_EVENT, onThemeChange);
  }, []);

  const armCtrl = (on) => {
    ctrlArmedRef.current = on;
    setCtrlArmed(on);
  };

  const showClip = useCallback((next, hideAfterMs) => {
    clearTimeout(clipTimerRef.current);
    setClip(next);
    if (hideAfterMs) clipTimerRef.current = setTimeout(() => setClip(null), hideAfterMs);
  }, []);

  // A program asked to copy `text` (OSC 52). Try right away; iOS allows it
  // only shortly after a tap, so otherwise the bar's Copy button does it.
  const offerCopy = useCallback((text) => {
    const now = Date.now();
    const last = lastCopyRef.current;
    if (text === last.text && now - last.at < COPY_DEDUPE_MS) return;
    lastCopyRef.current = { text, at: now };
    writeClipboard(text).then(
      () => showClip({ text, state: "copied" }, 2500),
      () => showClip({ text, state: "pending" }),
    );
  }, [showClip]);
  const offerCopyRef = useRef(offerCopy);
  offerCopyRef.current = offerCopy;

  // Inside a tap: allowed everywhere.
  const copyText = useCallback((text) => {
    writeClipboard(text).then(
      () => showClip({ text, state: "copied" }, 2000),
      () => showClip({ text, state: "failed" }),
    );
  }, [showClip]);

  // Input to the PTY, if the socket is open.
  const transmit = useCallback((data) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "input", data }));
    }
  }, []);

  // Keystrokes, key-bar keys and xterm's replies. Behind a held paste they
  // wait too, so a Return typed after the paste can't overtake it.
  const sendInput = useCallback((data) => {
    if (heldRef.current.length) heldRef.current.push({ data });
    else transmit(data);
  }, [transmit]);

  // A paste goes out now only into an attached terminal whose socket is
  // known to work (see noteAttachOutput and the resume check).
  const canDeliver = useCallback(() => {
    const ws = wsRef.current;
    return ws?.readyState === WebSocket.OPEN && attachedRef.current && !probeTimerRef.current;
  }, []);

  // Send what was held, in order. Pastes are bracketed for the mode the
  // terminal is in now: after a re-attach xterm starts with bracketed paste
  // off until tmux's redraw turns it back on, and an unbracketed multi-line
  // paste runs (bash) or submits (Claude Code) line by line.
  const flushHeld = useCallback(() => {
    const held = heldRef.current;
    if (!held.length || !canDeliver()) return;
    heldRef.current = [];
    const bracketed = !!termRef.current?.modes?.bracketedPasteMode;
    let chars = 0;
    for (const item of held) {
      if (item.paste == null) {
        transmit(item.data);
      } else {
        transmit(bracketed ? BRACKET_START + item.paste + BRACKET_END : item.paste);
        chars += item.chars;
      }
    }
    if (chars) showClip({ text: "", state: "pasted", detail: charCount(chars) }, PASTED_BAR_MS);
  }, [canDeliver, transmit, showClip]);

  // No connection coming (retries used up, or the session ended).
  const dropHeld = useCallback(() => {
    const hadPaste = heldRef.current.some((item) => item.paste != null);
    heldRef.current = [];
    if (hadPaste) showClip({ text: "", state: "paste-dropped" }, 6000);
  }, [showClip]);

  // `data`: the input xterm made of a paste that can't go out yet.
  const holdPaste = useCallback((data, chars) => {
    const body =
      data.startsWith(BRACKET_START) && data.endsWith(BRACKET_END)
        ? data.slice(BRACKET_START.length, -BRACKET_END.length)
        : data;
    const held = heldRef.current;
    // Tapping Paste again while it waits is a retry, not a second paste.
    if (held[held.length - 1]?.paste !== body) held.push({ paste: body, chars });
    showClip({ text: "", state: "paste-held" });
  }, [showClip]);

  // Every paste: the Paste key's and the system's. xterm turns the text into
  // input (onData), which goes out now or is held until the terminal is attached.
  const pasteText = useCallback((text, fromKey) => {
    const t = termRef.current;
    if (!t) return;
    if (!text) {
      showClip({ text: "", state: "paste-empty" }, 2500);
      return;
    }
    const chars = [...text].length;
    const now = canDeliver() && !heldRef.current.length;
    pasteRouteRef.current = now ? { send: true } : { chars };
    // Not try/finally: the React Compiler lint skips components that use it.
    try {
      t.paste(text);
    } catch (err) {
      pasteRouteRef.current = null;
      throw err;
    }
    pasteRouteRef.current = null;
    // Hidden input (passwords, `read -s`) shows nothing: confirm it arrived.
    if (now && fromKey) showClip({ text: "", state: "pasted", detail: charCount(chars) }, PASTED_BAR_MS);
  }, [canDeliver, showClip]);

  const pasteFromClipboard = useCallback(() => {
    let read;
    try {
      read = navigator.clipboard.readText();
    } catch (err) {
      read = Promise.reject(err);
    }
    read.then(
      (text) => pasteText(text, true),
      () => showClip({ text: "", state: "paste-failed" }, 4000),
    );
  }, [pasteText, showClip]);

  const openSelect = () => {
    const t = termRef.current;
    if (!t?.buffer) return;
    t.blur?.(); // drop the soft keyboard so the text can be selected
    setSelectText(bufferText(t.buffer.active));
  };
  const closeSelect = () => {
    setSelectText(null);
    termRef.current?.focus();
  };
  // Newest output is at the bottom.
  useLayoutEffect(() => {
    if (selectText != null && selectRef.current) {
      selectRef.current.scrollTop = selectRef.current.scrollHeight;
    }
  }, [selectText]);

  // Fit terminal to container and propagate the new grid to the PTY
  const doFit = useCallback(() => {
    try {
      fitRef.current?.fit();
    } catch {
      return;
    }
    const t = termRef.current;
    const ws = wsRef.current;
    if (t && ws?.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "resize", cols: t.cols, rows: t.rows }));
    }
  }, []);

  // `ws`'s first output: tmux has attached. Once its redraw is over and
  // parsed, the terminal counts as attached and held input goes out.
  const noteAttachOutput = useCallback((ws) => {
    const now = Date.now();
    if (!firstFrameAtRef.current) firstFrameAtRef.current = now;
    const wait = Math.max(0, Math.min(ATTACH_QUIET_MS, firstFrameAtRef.current + ATTACH_SETTLE_MAX_MS - now));
    clearTimeout(settleTimerRef.current);
    settleTimerRef.current = setTimeout(() => {
      const t = termRef.current;
      if (!t || wsRef.current !== ws) return;
      // Runs after xterm has parsed everything written before it.
      t.write("", () => {
        if (unmountedRef.current || wsRef.current !== ws) return;
        attachedRef.current = true;
        flushHeld();
      });
    }, wait);
  }, [flushHeld]);

  // A dropped socket (or a failed ticket fetch): re-attach silently, up to
  // 3 times; while backgrounded, the moment the page is visible again.
  const retryAfterDrop = useCallback(() => {
    if (unmountedRef.current || serverEndedRef.current) return;
    if (document.hidden) {
      // Backgrounded — reconnect the moment we're visible again
      pendingVisRef.current = true;
      setStatus("disconnected");
      return;
    }
    if (retriesRef.current < 3) {
      retriesRef.current += 1;
      setStatus("connecting");
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = setTimeout(() => {
        if (!unmountedRef.current) reconnectRef.current?.();
      }, 800 * retriesRef.current);
    } else {
      setStatus("disconnected");
      dropHeld();
    }
  }, [dropHeld]);

  // The server ended the session: no retries. api.js's expiry flow
  // (auth-expired) takes the app to /login.
  const endSession = useCallback(() => {
    serverEndedRef.current = true;
    setStatus("error");
    setErrMsg(SESSION_ENDED_MSG);
    dropHeld();
  }, [dropHeld]);

  // `sessionToken`: the stored session the ticket was minted for, so a
  // session-ending close never expires a newer login from another tab.
  const openSocket = useCallback((ticket, sessionToken) => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const path = shell ? "/ws/terminal-shell" : `/ws/terminal/${encodeURIComponent(agentId)}`;
    const url =
      `${proto}//${window.location.host}${path}` +
      (ticket ? `?ticket=${encodeURIComponent(ticket)}` : "");
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    wsRef.current = ws;

    ws.onopen = () => {
      pendingVisRef.current = false;
      setStatus("connected");
      doFit();
      termRef.current?.focus();
    };
    ws.onmessage = (ev) => {
      // Only a frame proves the attach: the server accepts before its auth
      // check (4001) and before a store error (1011), so resetting the
      // retries on open would loop forever on a persistent failure.
      retriesRef.current = 0;
      // Any frame answers the resume check: the socket works.
      if (probeTimerRef.current && wsRef.current === ws) {
        clearTimeout(probeTimerRef.current);
        probeTimerRef.current = null;
        flushHeld();
      }
      if (typeof ev.data === "string") {
        let m;
        try {
          m = JSON.parse(ev.data);
        } catch {
          return;
        }
        if (m.type === "exit") {
          serverEndedRef.current = true;
          setStatus("exited");
          dropHeld();
        } else if (m.type === "error") {
          serverEndedRef.current = true;
          setStatus("error");
          setErrMsg(m.message || "Connection error");
          dropHeld();
        }
        return;
      }
      termRef.current?.write(new Uint8Array(ev.data));
      if (!attachedRef.current && wsRef.current === ws) noteAttachOutput(ws);
    };
    ws.onclose = (ev) => {
      // A superseded socket closing late must not start another retry.
      if (unmountedRef.current || serverEndedRef.current || wsRef.current !== ws) return;
      // The close answers the resume check; the retry below re-attaches.
      clearTimeout(probeTimerRef.current);
      probeTimerRef.current = null;
      const endReason = wsSessionEndReason(ev);
      if (endReason) {
        const current = getAuthToken();
        if (!(sessionToken && current && current !== sessionToken)) {
          endSession();
          expireSession(endReason, { requestToken: sessionToken, source: "ws-terminal" }).catch(() => {});
          return;
        }
        // That session was already replaced by a newer login: retry with it.
      }
      // Opened without a ticket, yet the server wants one (DISABLE_AUTH was
      // flipped off under this tab): re-run the auth check; once AuthGuard
      // knows auth is on, this overlay reconnects with a ticket.
      if (!ticket && ev?.code === WS_AUTH_CLOSE_CODE) {
        Promise.resolve().then(() => refreshAuthRef.current?.()).catch(() => {});
      }
      retryAfterDrop();
    };
  }, [agentId, shell, doFit, endSession, retryAfterDrop, flushHeld, dropHeld, noteAttachOutput]);

  const connect = useCallback(() => {
    clearTimeout(reconnectTimerRef.current); // this connect supersedes a queued retry
    setStatus("connecting");
    setErrMsg("");
    serverEndedRef.current = false;
    // Not attached until the new socket's tmux has redrawn; held input stays held.
    attachedRef.current = false;
    firstFrameAtRef.current = 0;
    clearTimeout(settleTimerRef.current);
    clearTimeout(probeTimerRef.current);
    probeTimerRef.current = null;
    // The old socket (if any) was closed by reconnect(); its late onclose
    // is ignored from here on.
    wsRef.current = null;
    const sessionToken = getAuthToken();
    const gen = ++connectGenRef.current;
    if (!useTicket) {
      ticketInFlightRef.current = false;
      openSocket(null, sessionToken);
      return;
    }
    ticketInFlightRef.current = true;
    withTimeout((signal) => fetchWsTicket({ signal }), WS_HANDSHAKE_TIMEOUT_MS).then(
      (r) => {
        if (gen !== connectGenRef.current || unmountedRef.current) return;
        ticketInFlightRef.current = false;
        openSocket(r?.ticket || null, sessionToken);
      },
      (err) => {
        if (gen !== connectGenRef.current || unmountedRef.current) return;
        ticketInFlightRef.current = false;
        if (err instanceof AuthError) {
          const current = getAuthToken();
          // api.js already ran the expiry flow — unless a newer login won.
          if (current && current !== sessionToken) retryAfterDrop();
          else endSession();
          return;
        }
        retryAfterDrop();
      },
    );
  }, [useTicket, openSocket, endSession, retryAfterDrop]);

  const reconnect = useCallback(() => {
    try {
      wsRef.current?.close();
    } catch {}
    termRef.current?.reset();
    connect();
  }, [connect]);
  const reconnectRef = useRef(null);
  reconnectRef.current = reconnect;

  // Mount: create terminal, wire input, connect, observe resizes
  useEffect(() => {
    unmountedRef.current = false;
    const term = new Terminal({
      cursorBlink: true,
      // Follows Settings > Text size like the rest of the UI.
      fontSize: termFontSize(),
      fontFamily: TERM_FONT,
      theme: getTerminalTheme(),
      scrollback: 2000,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    termRef.current = term;
    fitRef.current = fit;
    term.open(mountRef.current);
    try {
      fit.fit();
    } catch {}

    // OSC 52: a program sets the clipboard (lib/terminalClipboard.js). Only
    // test doubles of Terminal lack a parser.
    term.parser?.registerOscHandler(52, (data) => {
      const text = parseOsc52(data);
      if (text) offerCopyRef.current(text);
      return true;
    });

    term.onData((d) => {
      // A paste from pasteText(): out now, or held until attached.
      const route = pasteRouteRef.current;
      if (route) {
        if (route.send) transmit(d);
        else holdPaste(d, route.chars);
        return;
      }
      let out = d;
      if (ctrlArmedRef.current) {
        if (d.length === 1) {
          const c = d.toUpperCase().charCodeAt(0);
          if (c >= 64 && c <= 95) out = String.fromCharCode(c & 0x1f);
        }
        ctrlArmedRef.current = false;
        setCtrlArmed(false);
      }
      sendInput(out);
    });

    // The system's paste (⌘V, the iOS menu) takes the Paste key's path;
    // capturing here comes before xterm's own handler.
    const mountEl = mountRef.current;
    const onSystemPaste = (e) => {
      const text = e.clipboardData?.getData("text/plain");
      if (text == null) return;
      e.preventDefault();
      e.stopPropagation();
      pasteText(text, false);
    };
    mountEl.addEventListener("paste", onSystemPaste, true);

    connect();

    // Container resize (rotation, split view) → refit
    let raf = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(doFit);
    });
    ro.observe(mountRef.current);

    // Soft keyboard: pin the pane to the *visual* viewport — shrink to its
    // height AND translate by its offsetTop. iOS scrolls the page to keep
    // the focused input visible, so height alone leaves a strip of the
    // underlying app peeking out right above the keyboard.
    const vv = window.visualViewport;
    const onVV = () => {
      if (rootRef.current && vv) {
        const h = Math.round(vv.height);
        const shrunk = h < window.innerHeight - 30;
        rootRef.current.style.height = shrunk ? `${h}px` : "";
        rootRef.current.style.transform =
          shrunk && vv.offsetTop > 1
            ? `translateY(${Math.round(vv.offsetTop)}px)`
            : "";
      }
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(doFit);
    };
    vv?.addEventListener("resize", onVV);
    vv?.addEventListener("scroll", onVV);

    // Keepalive: mobile networks and proxies drop idle sockets; the
    // backend answers {"type":"pong"} and the traffic keeps NAT mappings
    // warm while the terminal is just being read.
    const keepalive = setInterval(() => {
      const w = wsRef.current;
      if (w?.readyState === WebSocket.OPEN) {
        w.send(JSON.stringify({ type: "ping" }));
      }
    }, 25000);

    // Coming back from background: iOS suspends the socket; re-attach
    // immediately instead of showing a stale screen + manual button.
    const onVis = () => {
      if (document.hidden) {
        hiddenAtRef.current = Date.now();
        return;
      }
      const awayMs = hiddenAtRef.current ? Date.now() - hiddenAtRef.current : 0;
      hiddenAtRef.current = 0;
      if (unmountedRef.current || serverEndedRef.current) return;
      if (ticketInFlightRef.current) return; // its socket follows
      const w = wsRef.current;
      const dead =
        pendingVisRef.current ||
        !w ||
        w.readyState === WebSocket.CLOSED ||
        w.readyState === WebSocket.CLOSING;
      if (dead) {
        pendingVisRef.current = false;
        retriesRef.current = 0;
        reconnectRef.current?.();
        return;
      }
      // Still "open" after time away: it may have died without the browser
      // noticing, and would swallow the next input. Pastes wait for the
      // server to answer a ping; no answer → re-attach.
      if (
        awayMs >= RESUME_CHECK_AFTER_MS &&
        w.readyState === WebSocket.OPEN &&
        attachedRef.current &&
        !probeTimerRef.current
      ) {
        probeTimerRef.current = setTimeout(() => {
          probeTimerRef.current = null;
          if (unmountedRef.current || serverEndedRef.current || wsRef.current !== w) return;
          retriesRef.current = 0;
          reconnectRef.current?.();
        }, RESUME_CHECK_TIMEOUT_MS);
        w.send(JSON.stringify({ type: "ping" }));
      }
    };
    document.addEventListener("visibilitychange", onVis);

    return () => {
      unmountedRef.current = true;
      clearTimeout(clipTimerRef.current);
      clearTimeout(settleTimerRef.current);
      clearTimeout(probeTimerRef.current);
      mountEl.removeEventListener("paste", onSystemPaste, true);
      document.removeEventListener("visibilitychange", onVis);
      clearInterval(keepalive);
      clearTimeout(reconnectTimerRef.current);
      vv?.removeEventListener("resize", onVV);
      vv?.removeEventListener("scroll", onVV);
      ro.disconnect();
      cancelAnimationFrame(raf);
      try {
        wsRef.current?.close();
      } catch {}
      term.dispose();
      termRef.current = null;
    };
  }, [connect, doFit, sendInput, transmit, holdPaste, pasteText]);

  const handleKeyButton = (key) => {
    if (key.ctrl) {
      armCtrl(!ctrlArmedRef.current);
      return;
    }
    if (ctrlArmedRef.current && key.seq.length === 1) {
      // e.g. Ctrl+Tab is meaningless here, but Ctrl+letter via bar stays consistent
      const c = key.seq.toUpperCase().charCodeAt(0);
      sendInput(c >= 64 && c <= 95 ? String.fromCharCode(c & 0x1f) : key.seq);
      armCtrl(false);
      return;
    }
    sendInput(key.seq);
  };

  const meta = STATUS_META[status] || STATUS_META.connecting;
  const showBanner = status === "disconnected" || status === "exited" || status === "error";

  return createPortal(
    // Outer backdrop never resizes: even while the inner pane is being
    // shrunk/translated around the soft keyboard, the app underneath can
    // never peek through.
    <div
      className="fixed inset-0 z-[120] overflow-hidden"
      style={{ background: termTheme.background }}
    >
      {/* iOS zooms into focused inputs with font-size < 16px; xterm's hidden
          helper textarea triggers that. Scoped override while overlay is open. */}
      <style>{`.xterm-helper-textarea { font-size: 16px !important; }`}</style>
      <div
        ref={rootRef}
        className="absolute inset-x-0 top-0 h-full flex flex-col safe-area-pt"
      >

      {/* Header */}
      <div className="shrink-0 h-11 flex items-center gap-2 px-2 border-b border-divider bg-surface">
        <button
          type="button"
          onClick={onClose}
          title="Close (detach — session keeps running)"
          className="w-8 h-8 flex items-center justify-center rounded-lg text-dim hover:text-heading hover:bg-hover transition-colors"
        >
          <ArrowLeft className="w-4.5 h-4.5" strokeWidth={2} />
        </button>
        <span
          className="w-2 h-2 rounded-full shrink-0"
          style={{
            background: meta.color,
            animation: status === "connecting" ? "pulse 1.2s ease-in-out infinite" : "none",
          }}
        />
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-medium text-heading truncate leading-tight">
            {shell ? "Terminal" : agentName || "Terminal"}
          </div>
          <div className="text-[10px] text-dim leading-tight">
            {shell ? `tmux ${APP_SLUG}-shell` : "tmux"} · {meta.label}
          </div>
        </div>
        <button
          type="button"
          onClick={openSelect}
          title="Select text to copy"
          aria-label="Select text"
          className="w-8 h-8 flex items-center justify-center rounded-lg text-dim hover:text-heading hover:bg-hover transition-colors"
        >
          <TextSelect className="w-4 h-4" strokeWidth={2} />
        </button>
        <div className="text-[10px] text-faint pr-1 text-right shrink-0">
          close = detach only
        </div>
      </div>

      {/* Terminal */}
      <div className="flex-1 min-h-0 relative pl-2 pt-1" style={{ background: termTheme.background }}>
        <div ref={mountRef} className="absolute inset-0 pl-2 pr-1 pt-1" />
        {selectText != null && (
          <div className="absolute inset-0 z-30 flex flex-col" style={{ background: termTheme.background }}>
            <div className="shrink-0 flex items-center gap-2 px-3 h-10 border-b border-divider bg-surface">
              <span className="text-[12px] text-dim flex-1 truncate">
                {TOUCH_DEVICE ? "Long-press to select text, then Copy" : "Select text, then copy it"}
              </span>
              <button
                type="button"
                onClick={() => copyText(selectText)}
                className="px-2.5 py-1 rounded-md text-[12px] font-medium bg-input text-body hover:bg-hover transition-colors"
              >
                Copy all
              </button>
              <button
                type="button"
                onClick={closeSelect}
                className="px-2.5 py-1 rounded-md text-[12px] font-semibold bg-accent text-accent-ink hover:opacity-90 transition-opacity"
              >
                Done
              </button>
            </div>
            <pre
              ref={selectRef}
              data-testid="terminal-select-text"
              className="flex-1 min-h-0 overflow-auto m-0 px-3 py-2 whitespace-pre-wrap break-all select-text"
              style={{ color: termTheme.foreground, fontFamily: TERM_FONT, fontSize: termFontSize(), WebkitUserSelect: "text" }}
            >
              {selectText || " "}
            </pre>
          </div>
        )}
        {/* At the top: the prompt being typed into is at the bottom. */}
        {clip && (
          <div
            role="status"
            className="absolute left-2 right-2 top-2 z-40 flex items-start gap-2 px-3 py-2 rounded-xl border border-edge bg-surface shadow-lg"
          >
            {clip.state === "copied" || clip.state === "pasted" ? (
              <Check className="w-4 h-4 mt-0.5 shrink-0 text-ok" strokeWidth={2.5} />
            ) : PASTE_STATES.has(clip.state) ? (
              <ClipboardPaste className="w-4 h-4 mt-0.5 shrink-0 text-accent" strokeWidth={2} />
            ) : (
              <ClipboardCopy className="w-4 h-4 mt-0.5 shrink-0 text-accent" strokeWidth={2} />
            )}
            <div className="min-w-0 flex-1">
              <div className="text-[12px] font-medium text-heading">{CLIP_TITLES[clip.state]}</div>
              {/* Pastes never show their text: it may be a password or a key. */}
              {clip.detail && <div className="text-[11px] text-dim">{clip.detail}</div>}
              {clip.text && (
                <div
                  className={`text-[11px] text-dim font-mono ${
                    clip.state === "failed"
                      ? "select-text whitespace-pre-wrap break-all max-h-24 overflow-auto"
                      : "truncate"
                  }`}
                >
                  {clip.text}
                </div>
              )}
            </div>
            {/* pointerup, not pointerdown: a touch's pointerup is what iOS
                counts as the tap that may write the clipboard.
                preventDefault keeps the soft keyboard up. */}
            {clip.state === "pending" && (
              <button
                type="button"
                onPointerDown={(e) => e.preventDefault()}
                onPointerUp={() => copyText(clip.text)}
                className="shrink-0 px-3 py-1.5 rounded-lg bg-accent text-accent-ink text-[13px] font-semibold"
              >
                Copy
              </button>
            )}
            <button
              type="button"
              aria-label="Dismiss"
              onPointerDown={(e) => e.preventDefault()}
              onPointerUp={() => showClip(null)}
              className="shrink-0 w-7 h-7 -mr-1 flex items-center justify-center rounded-lg text-dim hover:text-heading hover:bg-hover"
            >
              <X className="w-4 h-4" strokeWidth={2} />
            </button>
          </div>
        )}
        {showBanner && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/60">
            <div className="flex flex-col items-center gap-3 px-6 py-5 rounded-2xl border border-edge bg-surface">
              <div className="text-sm text-body">
                {status === "error"
                  ? errMsg || "Connection error"
                  : status === "exited"
                    ? "tmux client detached"
                    : "Connection lost"}
              </div>
              <button
                type="button"
                onClick={reconnect}
                className="flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-accent-90 text-accent-ink text-sm transition-opacity hover:opacity-90"
              >
                <RotateCw className="w-3.5 h-3.5" strokeWidth={2} />
                Reconnect
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Mobile key bar */}
      {TOUCH_DEVICE && (
        <div
          className="shrink-0 flex items-stretch gap-1 px-1.5 pt-1 border-t border-divider bg-surface"
          style={{ paddingBottom: "max(0.25rem, env(safe-area-inset-bottom))" }}
        >
          {KEYS.map((k) => (
            <button
              key={k.label}
              type="button"
              // pointerdown + preventDefault keeps focus (and the soft
              // keyboard) on the terminal while tapping bar keys. Paste
              // reads the clipboard on pointerup, which iOS counts as a tap.
              onPointerDown={(e) => {
                e.preventDefault();
                if (!k.paste) handleKeyButton(k);
              }}
              onPointerUp={k.paste ? pasteFromClipboard : undefined}
              className={`flex-1 h-9 rounded-md text-[13px] font-medium transition-colors ${
                k.ctrl && ctrlArmed
                  ? "bg-accent text-accent-ink"
                  : "bg-input text-body active:bg-hover"
              }`}
            >
              {k.label}
            </button>
          ))}
        </div>
      )}
      </div>
    </div>,
    document.body
  );
}
