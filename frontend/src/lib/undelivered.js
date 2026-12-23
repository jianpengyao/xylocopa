import { useSyncExternalStore } from "react";
import { safeSetItem } from "./safeStorage";

// Messages that the server has not confirmed, per chat. Each one is stored
// before its request and removed when that succeeds. So it is still there when
// the chat was left, after a reload, and also if the phone closed the app in
// the middle of the request.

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

/** Before a retry, or because the user dismissed it. */
export function dropUndelivered(agentId, messageId) {
  const others = (message) => message.id !== messageId;
  store(agentId, stored(agentId).filter(others));
  show(agentId, list(agentId).filter(others));
}

/** Runs `send()` for a new message. False if it failed; then the chat shows it as undelivered. */
export async function deliver(agentId, content, send) {
  const message = {
    id: `failed-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    content,
    created_at: new Date().toISOString(),
  };
  list(agentId); // read first, so that the new one doesn't count as left behind
  store(agentId, [...stored(agentId), message]);
  try {
    await send();
  } catch {
    show(agentId, [...list(agentId), message]);
    return false;
  }
  store(agentId, stored(agentId).filter((other) => other.id !== message.id));
  return true;
}
