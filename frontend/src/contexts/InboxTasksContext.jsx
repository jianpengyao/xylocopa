import { createContext, useContext, useState, useEffect, useCallback, useRef, useMemo } from "react";
import { fetchTasksV2, fetchTaskCounts, clog } from "../lib/api";
import { cacheTaskBriefs } from "../lib/detailCache";
import { useWsEvent } from "../hooks/useWebSocket";
import usePageVisible from "../hooks/usePageVisible";

// Single source of truth for the inbox task list + per-perspective counts.
// Replaces the per-TasksPage useState + setInterval pair so split-screen
// panes (and the keep-mounted main TasksPage) all share one fetch and one
// React state — no duplicate polls, no duplicate InboxView mounts re-running
// 28-card render+layout from a fresh array reference.

const INBOX_POLL_MS = 5000;
const COUNTS_POLL_MS = 10000;

const StateContext = createContext(null);
const ActionsContext = createContext(null);

const _fallbackState = { tasks: [], counts: {}, loading: true, error: null, version: 0, seeded: false };
const _fallbackActions = { refetch: () => {}, refetchCounts: () => {} };

export function InboxTasksProvider({ children }) {
  const [tasks, setTasks] = useState([]);
  const [counts, setCounts] = useState({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const [seeded, setSeeded] = useState(false);
  const visible = usePageVisible();

  const prevHashRef = useRef("");

  const refetch = useCallback(async () => {
    const t0 = performance.now();
    try {
      const data = await fetchTasksV2(`statuses=INBOX&limit=1000`);
      const t1 = performance.now();
      const list = Array.isArray(data) ? data : [];
      cacheTaskBriefs(list);
      // Skip setState on no-op polls. The whole list is compared, so no field
      // that a card shows can be forgotten here.
      const hash = JSON.stringify(list);
      const changed = hash !== prevHashRef.current;
      prevHashRef.current = hash;
      clog(`[tasks] fetch ${(t1 - t0).toFixed(0)}ms n=${list.length}${changed ? "" : " (no change)"}`);
      if (changed) {
        setTasks(list);
        setVersion((v) => v + 1);
      }
      setError(null);
      setSeeded(true);
    } catch (err) {
      console.warn("Failed to load inbox tasks", err);
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  const refetchCounts = useCallback(async () => {
    try {
      const data = await fetchTaskCounts();
      setCounts({
        INBOX: data.INBOX ?? 0,
        EXECUTING: (data.QUEUE ?? 0) + (data.ACTIVE ?? 0),
        DONE: data.DONE ?? 0,
        DONE_COMPLETED: data.DONE_COMPLETED ?? 0,
      });
    } catch (err) {
      console.warn("Failed to load task counts", err);
    }
  }, []);

  // Poll while document is visible. One shared poll for everyone.
  useEffect(() => {
    if (!visible) return;
    refetch();
    refetchCounts();
    const t = setInterval(refetch, INBOX_POLL_MS);
    const c = setInterval(refetchCounts, COUNTS_POLL_MS);
    return () => { clearInterval(t); clearInterval(c); };
  }, [visible, refetch, refetchCounts]);

  // WS-driven invalidation. `task_update` fires per single-task mutation
  // (PATCH endpoints); `tasks_invalidated` is the coalesced batch signal
  // (e.g. defer-sweep) — both reach the same full-refetch path here.
  useWsEvent((event) => {
    if (event.type !== "task_update" && event.type !== "tasks_invalidated") return;
    refetch();
    refetchCounts();
  });

  const state = useMemo(() => ({ tasks, counts, loading, error, version, seeded }), [tasks, counts, loading, error, version, seeded]);
  const actions = useMemo(() => ({ refetch, refetchCounts }), [refetch, refetchCounts]);

  return (
    <StateContext.Provider value={state}>
      <ActionsContext.Provider value={actions}>
        {children}
      </ActionsContext.Provider>
    </StateContext.Provider>
  );
}

export function useInboxTasks() {
  return useContext(StateContext) || _fallbackState;
}

export function useInboxTasksActions() {
  return useContext(ActionsContext) || _fallbackActions;
}
