// A project can have another name on screen than its folder. Agents and tasks only know the folder.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { browser, fakeServer, openApp, settle, tap, type } from "../lib/fakeServer.testutil";
import AgentsPage from "./AgentsPage";
import NewTaskPage from "./NewTaskPage";
import TaskDetailPage from "./TaskDetailPage";
import TasksPage from "./TasksPage";

const project = { name: "demo", display_name: "Garden Shed", active: true, agent_active: 0, agent_count: 1, last_activity: null, emoji: null };
const agent = (id, project) => ({
  id, name: `Agent ${id}`, project, status: "IDLE", unread_count: 0, last_message_preview: "words", created_at: "2026-01-01T10:00:00Z",
});
const task = {
  id: "t1", title: "Water", description: null, project_name: "demo", status: "INBOX", sort_order: 0, attempt_number: 1,
  created_at: "2026-01-01T10:00:00Z", use_worktree: false,
};

let server;
beforeEach(() => {
  browser();
  server = fakeServer({
    "GET /api/projects": [project],
    "GET /api/projects/folders": [project],
    "GET /api/agents": [agent("a1", "demo"), agent("a2", "other")],
    "GET /api/messages/search": { total: 0, results: [] },
    "GET /api/v2/tasks": [task],
    "GET /api/v2/tasks/t1": task,
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const theme = { theme: "dark", onToggleTheme: () => {} };
const chats = () => openApp({ "/agents": <AgentsPage {...theme} /> }, "/agents");
const rows = () => [...document.querySelectorAll("[data-agent-id]")].map((el) => el.dataset.agentId).sort();

it("is on the chats, which are found by it and by the folder", async () => {
  await chats();
  expect(screen.getByText("Garden Shed")).toBeInTheDocument();
  expect(screen.getByText("other")).toBeInTheDocument();
  for (const words of ["shed", "demo"]) {
    await type(document.querySelector("input[placeholder^='Search']"), words);
    await settle();
    expect(rows()).toEqual(["a1"]);
  }
});

it.each([
  ["the inbox", { "/x": <TasksPage {...theme} /> }, "/x"],
  ["the page of a task", { "/x/:id": <TaskDetailPage {...theme} /> }, "/x/t1"],
])("is on the tasks: %s", async (_, routes, path) => {
  await openApp(routes, path);
  expect(screen.getAllByText("Garden Shed").length).toBeGreaterThan(0);
  expect(screen.queryByText("demo")).toBeNull();
});

it("is on a new task, which still goes to the folder", async () => {
  await openApp({ "/new": <NewTaskPage /> }, "/new");
  await tap(screen.getByText("Pick a project"));
  await settle(50); // the list opens after two frames
  await tap(screen.getByText("Garden Shed"));
  await settle(300); // and is gone after 250 ms
  expect(localStorage.getItem("draft:new-task:project")).toBe("demo");
  expect(screen.queryByText("Pick a project")).toBeNull();
  expect(screen.getByText("Garden Shed")).toBeInTheDocument();
});

it("changes on a new task that is open while another device renames the folder", async () => {
  localStorage.setItem("draft:new-task:project", "demo");
  await openApp({ "/new": <NewTaskPage /> }, "/new");
  expect(screen.getByText("Garden Shed")).toBeInTheDocument();
  const renamed = { ...project, name: "hut", display_name: "Hut", former_names: ["demo"] };
  server.routes["GET /api/projects"] = server.routes["GET /api/projects/folders"] = [renamed];
  await server.push("project_update", { name: "hut" });
  await settle();
  expect(localStorage.getItem("draft:new-task:project")).toBe("hut");
  await tap(screen.getByText("Hut"));
  await settle(50);
  expect(screen.getAllByText("Hut")).toHaveLength(2); // chosen, and in the list
  expect(screen.queryByText("Garden Shed")).toBeNull();
});

it("is there after a reload before the server has answered", async () => {
  await chats();
  document.body.innerHTML = "";
  server.routes["GET /api/projects/folders"] = () => new Promise(() => {});
  await chats();
  expect(screen.getByText("Garden Shed")).toBeInTheDocument();
});
