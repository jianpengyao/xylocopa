import { createContext, useContext, useState, useEffect, useCallback, useRef, useMemo } from "react";
import { fetchAllFolders, fetchTrashFolders, clog } from "../lib/api";
import { named } from "../lib/brand";
import { cacheProjectBriefs } from "../lib/detailCache";
import { moveToNamesNow, namesNow } from "../lib/formerNames";
import { safeSetItem } from "../lib/safeStorage";
import usePageVisible from "../hooks/usePageVisible";
import { useWsEvent } from "../hooks/useWebSocket";

// Single source of truth for the project folder list. Replaces the
// per-ProjectsPage useState + setInterval(load, 10000) so the keep-mounted
// main ProjectsPage and any split-screen pane that mounts ProjectsPage or
// ProjectDetailPage all share one fetch and one stable array reference —
// downstream useMemo (sortedAll, filtered) stops invalidating across pane
// mounts because `folders` keeps the same identity unless the data changed.

const POLL_MS = 10000;

// [[name of the folder, name on screen], …] where they differ. Kept in the browser: the
// pages show these names before the first answer of the server.
const NAMES_KEY = named("project-names");

const StateContext = createContext(null);
const ActionsContext = createContext(null);
const NameContext = createContext((name) => name);

const _fallbackState = { folders: [], trashFolders: [], loading: true, error: null, version: 0, seeded: false };
const _fallbackActions = { refetch: () => {} };

export function FoldersProvider({ children }) {
  const [folders, setFolders] = useState([]);
  const [trashFolders, setTrashFolders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [version, setVersion] = useState(0);
  const [seeded, setSeeded] = useState(false);
  const [names, setNames] = useState(() => localStorage.getItem(NAMES_KEY) || "[]");
  const visible = usePageVisible();

  const prevHashRef = useRef("");
  const prevTrashHashRef = useRef("");

  const refetch = useCallback(async () => {
    const t0 = performance.now();
    try {
      const [data, trash] = await Promise.all([
        fetchAllFolders(),
        fetchTrashFolders(),
      ]);
      const t1 = performance.now();
      const arr = Array.isArray(data) ? data : [];
      const trashArr = Array.isArray(trash) ? trash : [];
      cacheProjectBriefs(arr);
      const hash = JSON.stringify(arr); // all of it: cards and project pages read nearly every field
      const trashHash = trashArr.map((f) => f.name).join(",");
      const changed = hash !== prevHashRef.current;
      const trashChanged = trashHash !== prevTrashHashRef.current;
      prevHashRef.current = hash;
      prevTrashHashRef.current = trashHash;
      clog(`[projects] fetch ${(t1 - t0).toFixed(0)}ms n=${arr.length} dataChanged=${changed}`);
      if (changed) {
        moveToNamesNow(arr);
        setFolders(arr);
        setVersion((v) => v + 1);
        const own = arr.filter((f) => f.display_name && f.display_name !== f.name);
        const newNames = JSON.stringify(own.map((f) => [f.name, f.display_name]));
        setNames(newNames);
        safeSetItem(NAMES_KEY, newNames);
      }
      if (trashChanged) setTrashFolders(trashArr);
      setError(null);
      setSeeded(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  // Poll while document is visible. One shared poll for everyone.
  useEffect(() => {
    if (!visible) return;
    refetch();
    const t = setInterval(refetch, POLL_MS);
    return () => clearInterval(t);
  }, [visible, refetch]);

  // Cross-pane invalidation event (existing convention used by writers).
  useEffect(() => {
    const onChanged = () => refetch();
    window.addEventListener("projects-data-changed", onChanged);
    return () => window.removeEventListener("projects-data-changed", onChanged);
  }, [refetch]);

  // Cross-device WS invalidation: another device changed project settings
  // (emoji/toggles) or starred a session.
  useWsEvent(useCallback((event) => {
    if (event.type === "project_update") refetch();
  }, [refetch]));

  const state = useMemo(() => ({ folders, trashFolders, loading, error, version, seeded }), [folders, trashFolders, loading, error, version, seeded]);
  const actions = useMemo(() => ({ refetch }), [refetch]);
  const shownName = useMemo(() => {
    let byFolder;
    try { byFolder = new Map(JSON.parse(names)); } catch { byFolder = new Map(); }
    return (name) => byFolder.get(name) || name;
  }, [names]);

  return (
    <StateContext.Provider value={state}>
      <ActionsContext.Provider value={actions}>
        <NameContext.Provider value={shownName}>
          {children}
        </NameContext.Provider>
      </ActionsContext.Provider>
    </StateContext.Provider>
  );
}

export function useFolders() {
  return useContext(StateContext) || _fallbackState;
}

/** Another string whenever a project is added, renamed or removed, also on another device. */
export function useProjectNames() {
  const { folders } = useFolders();
  return useMemo(() => JSON.stringify(folders.filter((f) => f.active).map((f) => [f.name, f.display_name])), [folders]);
}

/** The project that is chosen on a page stays the chosen one when its folder is renamed. */
export function useFollowRename(project, setProject) {
  const { folders } = useFolders();
  useEffect(() => {
    const now = namesNow(folders).get(project);
    if (now) setProject(now);
  }, [folders, project, setProject]);
}

export function useFoldersActions() {
  return useContext(ActionsContext) || _fallbackActions;
}

/** (name) => what the project is called on screen. Agents and tasks name it by its folder. */
export function useProjectName() {
  return useContext(NameContext);
}
