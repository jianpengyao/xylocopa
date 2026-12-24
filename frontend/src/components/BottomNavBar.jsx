import { useEffect, useRef, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import useLongPress from "../hooks/useLongPress";
import { getOrbEnabled, ORB_EVENT } from "../lib/orbMode";

// Shared tab definitions — single source of truth for both App.jsx and SplitScreenPage
export const navTabs = [
  {
    to: "/tasks",
    key: "tasks",
    label: "Inbox",
    icon: (
      <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M20 13V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7m16 0v5a2 2 0 01-2 2H6a2 2 0 01-2-2v-5m16 0h-2.586a1 1 0 00-.707.293l-2.414 2.414a1 1 0 01-.707.293h-3.172a1 1 0 01-.707-.293l-2.414-2.414A1 1 0 006.586 13H4" />
      </svg>
    ),
  },
  {
    to: "/projects",
    key: "projects",
    label: "Projects",
    icon: (
      <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z" />
      </svg>
    ),
  },
  {
    to: "/new",
    label: "New",
    isCenter: true,
    icon: (
      <svg className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth={2.5} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v16m8-8H4" />
      </svg>
    ),
  },
  {
    to: "/agents",
    key: "agents",
    label: "Chats",
    icon: (
      <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
      </svg>
    ),
  },
  {
    to: "/git",
    label: "Git",
    icon: (
      <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M6 3v12M18 9a3 3 0 100-6 3 3 0 000 6zm0 0v3a3 3 0 01-3 3H9m-3 0a3 3 0 100 6 3 3 0 000-6z" />
      </svg>
    ),
  },
];

function CenterFab({ tab, onNewTask }) {
  const navigate = useNavigate();
  const location = useLocation();
  const isActive = location.pathname === tab.to;
  const longPressedRef = useRef(false);

  const handlers = useLongPress(
    // Long press → /new (New Project form; the deliberate "create project"
    // gesture). Vibration confirms.
    () => {
      longPressedRef.current = true;
      if (navigator.vibrate) navigator.vibrate(30);
      navigate("/new", { replace: true });
    },
    // Normal tap → NewTaskPage modal overlay.
    () => {
      if (onNewTask) onNewTask();
      else navigate("/new/task", { state: { backgroundLocation: location } });
    },
    500,
  );

  return (
    <button
      type="button"
      {...handlers}
      aria-label="New task"
      className={`flex items-center justify-center mx-auto -mt-4 w-13 h-13 rounded-full transition-[opacity,background-color] shadow-accent-fab select-none touch-none bg-accent text-accent-ink ${
        isActive ? "opacity-100" : "hover:opacity-90"
      }`}
    >
      {tab.icon}
    </button>
  );
}

/**
 * BottomNavBar — shared between App.jsx (main) and SplitScreenPage (panes).
 *
 * Props:
 *   badges        — optional { agents: number, projects: number }
 *   onDoubleTap   — optional (key, event) => void
 *   onProjectsTap — optional (event) => void  (custom Projects nav logic)
 *   className     — extra classes on the outer wrapper
 */
export default function BottomNavBar({ badges, onDoubleTap, onProjectsTap, onNewTask, className = "" }) {
  const location = useLocation();
  // Unread badge color pairs with whichever FAB is active: amber (attn
  // token) alongside the orb, classic red with the plain unread FAB.
  const [orbOn, setOrbOn] = useState(getOrbEnabled);
  useEffect(() => {
    const onChange = () => setOrbOn(getOrbEnabled());
    window.addEventListener(ORB_EVENT, onChange);
    return () => window.removeEventListener(ORB_EVENT, onChange);
  }, []);

  return (
    <div className={className}>
      <div
        className="glass-bar-nav rounded-[28px] grid grid-cols-5 items-center w-full"
        style={{ maxWidth: "24rem" }}
      >
        {navTabs.map((tab) =>
          tab.isCenter ? (
            <CenterFab key={tab.to} tab={tab} onNewTask={onNewTask} />
          ) : (
            <NavLink
              key={tab.to}
              to={tab.to}
              replace
              onClick={
                (tab.key === "agents" || tab.key === "tasks") && onDoubleTap
                  ? (e) => onDoubleTap(tab.key, e)
                  : tab.key === "projects" && onProjectsTap
                    ? onProjectsTap
                    : undefined
              }
              className={({ isActive }) => {
                const active = tab.key === "projects" ? location.pathname.startsWith("/projects") : isActive;
                return `relative flex flex-col items-center justify-center min-h-[58px] py-2.5 transition-colors ${
                  active ? "text-accent" : "text-dim hover:text-body"
                }`;
              }}
            >
              {tab.icon}
              <span className="text-[10px] mt-0.5">{tab.label}</span>
              {/* Same useUnread() total the attention FAB renders. Solid
                  fills on purpose — tinted tag-style pills were tried and
                  read as invisible at 16px: the classic red-500/white with
                  the plain unread FAB, solid amber (attn) with the orb. In
                  Cream and Pine .needs-you makes both orange. */}
              {tab.key === "agents" && badges?.agents > 0 && (
                <span className={`absolute top-1.5 left-[calc(50%+6px)] inline-flex items-center justify-center min-w-[16px] h-[16px] px-1 rounded-full needs-you ${orbOn ? "bg-attn" : "bg-red-500"} text-white text-[10px] font-bold leading-none`}>
                  {badges.agents > 99 ? "99+" : badges.agents}
                </span>
              )}
              {tab.key === "projects" && badges?.projects > 0 && (
                <span className="absolute top-1.5 left-[calc(50%+6px)] inline-flex items-center justify-center min-w-[16px] h-[16px] px-1 rounded-full needs-you bg-amber-500 text-white text-[10px] font-bold leading-none">
                  {badges.projects}
                </span>
              )}
            </NavLink>
          )
        )}
      </div>
    </div>
  );
}
