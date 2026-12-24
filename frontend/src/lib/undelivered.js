import { useSyncExternalStore } from "react";
import { safeSetItem } from "./safeStorage";
import { serverNow } from "./serverTime";

// Messages that the server has not confirmed, per chat. Each one is stored
// before its request and removed when that succeeds. So it is still there when
// the chat was left, after a reload, and also if the phone closed the app in
// the middle of the request. The server may have it nevertheless, when only its
// answer was lost: the id tells, and makes a second try harmless.

const storageKey = (agentId) => `draft:chat:${agentId}:undelivered`;
const stored = (agentId) => JSON.parse(localStorage.getItem(storageKey(agentId)) || "[]");

function store(agentId, messages) {
  if (messages.length) safeSetItem(storageKey(agentId), JSON.stringify(messages));
  else localStorage.removeItem(storageKey(agentId));
}

// chat -> what its page shows: what an earlier page left behind, and what
// failed since. A message on its way is only in the storage.
const shown = new Map();
const listeners = new Set();

function list(agentId) {
  if (!shown.has(agentId)) shown.set(agentId, stored(agentId));
  return shown.get(agentId);
}

function show(agentId, messages) {
  shown.set(agentId, messages);
  listeners.forEach((listener) => listener());
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The undelivered messages of a chat: [{id, content, created_at}] */
export function useUndelivered(agentId) {
  return useSyncExternalStore(subscribe, () => list(agentId));
}

/** The chat has these messages, or the user dismissed them. */
export function dropUndelivered(agentId, messages) {
  const ids = new Set(messages.map((message) => message.id));
  const others = (message) => !ids.has(message.id);
  if (list(agentId).every(others)) return;
  store(agentId, stored(agentId).filter(others));
  show(agentId, list(agentId).filter(others));
}

const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(16).padStart(2, "0")).join("");

export const newMessage = (content, more) => ({ id: newId(), content, created_at: new Date(serverNow()).toISOString(), ...more });

/** Keeps a message until `send()` has ended. If the page ends before that, the chat shows it as undelivered. */
export async function deliverOrThrow(agentId, message, send) {
  list(agentId); // read first, so that the new one doesn't count as left behind
  store(agentId, [...stored(agentId), message]);
  try {
    return await send();
  } finally {
    store(agentId, stored(agentId).filter((other) => other.id !== message.id));
  }
}

/**
 * Runs `send(id)` for a new message, or for an undelivered one of this chat.
 * False if it failed; then the chat shows it as undelivered.
 */
export async function deliver(agentId, content, send, undelivered = null) {
  const message = undelivered ?? newMessage(content);
  if (undelivered) dropUndelivered(agentId, [undelivered]);
  try {
    await deliverOrThrow(agentId, message, () => send(message.id));
  } catch {
    store(agentId, [...stored(agentId), message]);
    show(agentId, [...list(agentId), message]);
    return false;
  }
  return true;
}
