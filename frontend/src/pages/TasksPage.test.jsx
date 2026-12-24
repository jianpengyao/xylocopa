import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen } from "@testing-library/react";
import { browser, button, buttons, fakeServer, longPress, openApp, Refused, settle, tap, where, writes } from "../lib/fakeServer.testutil";
import TasksPage from "./TasksPage";

const task = (id, extra) => ({
  id, title: `Task ${id}`, description: null, project_name: "demo", status: "INBOX", sort_order: 0, attempt_number: 1,
  created_at: `2026-01-0${id.slice(1)}T10:00:00Z`, use_worktree: true, ...extra,
});

let server, tasks;
beforeEach(() => {
  browser();
  tasks = [task("t1"), task("t2"), task("t3", { project_name: null })];
  const leave = ({ params }) => { tasks = tasks.filter((t) => t.id !== params.id); return {}; };
  server = fakeServer({
    "GET /api/v2/tasks": () => tasks,
    "POST /api/v2/tasks/:id/dispatch": leave,
    "POST /api/v2/tasks/:id/cancel": leave,
    "PUT /api/v2/tasks/reorder": ({ body }) => { tasks = tasks.map((t) => ({ ...t, sort_order: body.task_ids.indexOf(t.id) })); },
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = () => openApp({ "/tasks": <TasksPage theme="dark" onToggleTheme={() => {}} /> }, "/tasks");
const cards = () => [...document.querySelectorAll("[data-card]")];
const titles = () => cards().map((c) => c.textContent.match(/Task t\d/)[0].slice(-2));
const card = (id) => screen.getByText(`Task ${id}`);
const select = async (...ids) => {
  await longPress(card(ids[0]));
  for (const id of ids.slice(1)) await tap(card(id));
};

describe("the inbox", () => {
  it("has the newest task first until the user gives it another order", async () => {
    await open();
    expect(titles()).toEqual(["t3", "t2", "t1"]);
    tasks = [task("t1", { sort_order: 1 }), task("t2", { sort_order: 2 }), task("t3", { sort_order: 0 })];
    await server.push("task_update", { task_id: "t1" });
    await settle();
    expect(titles()).toEqual(["t3", "t1", "t2"]);
  });

  it("keeps tasks that are set aside apart, the next one first", async () => {
    tasks[0].deferred_to = "2030-02-01T10:00:00Z";
    tasks[1].deferred_to = "2030-01-01T10:00:00Z";
    await open();
    expect(titles()).toEqual(["t3"]);
    await tap(button("Set aside (2)"));
    expect(titles()).toEqual(["t3", "t2", "t1"]);
  });

  it("says when it is empty, but not while it loads", async () => {
    tasks = [];
    let answer;
    server.routes["GET /api/v2/tasks"] = () => new Promise((resolve) => { answer = resolve; });
    await open();
    expect(screen.queryByText("Nothing saved")).toBeNull();
    await act(async () => answer([]));
    await settle();
    expect(screen.getByText("Nothing saved")).toBeInTheDocument();
  });

  it("isn't called empty when it couldn't be loaded, and comes after Retry", async () => {
    server.routes["GET /api/v2/tasks"] = () => { throw new Refused(500, "database is locked"); };
    await open();
    expect(screen.getByText("Couldn't load your Inbox: database is locked")).toBeInTheDocument();
    expect(screen.queryByText("Nothing saved")).toBeNull();
    server.routes["GET /api/v2/tasks"] = () => tasks;
    await tap(button("Retry"));
    expect(titles()).toEqual(["t3", "t2", "t1"]);
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("keeps the tasks while the server is away", async () => {
    await open();
    server.routes["GET /api/v2/tasks"] = () => { throw new Refused(500, "database is locked"); };
    await settle(5000);
    expect(titles()).toEqual(["t3", "t2", "t1"]);
  });

  it("shows why the queue could not start a task", async () => {
    await open();
    tasks = tasks.map((t) => (t.id === "t1" ? { ...t, error_message: "The project is archived" } : t));
    await server.push("task_update", { task_id: "t1" });
    await settle();
    expect(screen.getByText("The project is archived")).toBeInTheDocument();
  });
});

describe("dragging a card", () => {
  // jsdom has no layout: the cards lie below each other, 100 px each.
  beforeEach(() => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function rect() {
      const top = Math.max(0, cards().findIndex((c) => c === this || c.contains(this) || this.querySelector("[data-card]") === c)) * 100;
      return { top, bottom: top + 90, left: 0, right: 300, width: 300, height: 90, x: 0, y: top };
    });
  });
  const drag = async (id, by) => {
    const handle = card(id).closest("[data-card]").querySelector("[aria-roledescription=sortable]");
    const at = (y) => ({ isPrimary: true, button: 0, clientX: 10, clientY: y });
    await act(async () => fireEvent.pointerDown(handle, at(0)));
    for (const y of [Math.sign(by) * 10, by]) {
      await act(async () => fireEvent.pointerMove(document, at(y)));
      await settle(20);
    }
    await act(async () => fireEvent.pointerUp(document, at(by)));
    await settle(100); // for 50 ms after a drag, dnd-kit swallows clicks
  };

  it("saves the new order, and it is still there at the next visit", async () => {
    const first = await open();
    await drag("t3", 200);
    expect(server.asked("PUT /api/v2/tasks/reorder")[0].body).toEqual({ task_ids: ["t2", "t1", "t3"] });
    expect(titles()).toEqual(["t2", "t1", "t3"]);
    first.unmount();
    await open();
    expect(titles()).toEqual(["t2", "t1", "t3"]);
  });

  it("goes back to the old order and says why if it can't be saved", async () => {
    server.routes["PUT /api/v2/tasks/reorder"] = () => { throw new Refused(500, "database is locked"); };
    await open();
    await drag("t3", 200);
    expect(titles()).toEqual(["t3", "t2", "t1"]);
    expect(screen.getByText("Couldn't save the order: database is locked")).toBeInTheDocument();
  });

  it("moves all selected cards together", async () => {
    tasks.push(task("t4"));
    await open();
    await select("t4", "t3");
    await drag("t4", 300);
    expect(server.asked("PUT /api/v2/tasks/reorder")[0].body).toEqual({ task_ids: ["t2", "t1", "t4", "t3"] });
  });
});

describe("several tasks at once", () => {
  it("starts those that have a project", async () => {
    await open();
    await longPress(card("t1"));
    await tap(button("Select all"));
    await tap(button("Start 2"));
    expect(writes(server).sort()).toEqual(["POST /api/v2/tasks/t1/dispatch", "POST /api/v2/tasks/t2/dispatch"]);
    expect(screen.getByText("Started 2 tasks")).toBeInTheDocument();
    expect(titles()).toEqual(["t3"]);
  });

  it("says how many failed, and keeps only those selected", async () => {
    const start = server.routes["POST /api/v2/tasks/:id/dispatch"];
    server.routes["POST /api/v2/tasks/:id/dispatch"] = (request) => {
      if (request.params.id === "t1") throw new Refused(409, "worktree is in use");
      return start(request);
    };
    await open();
    await select("t1", "t2");
    await tap(button("Start 2"));
    expect(screen.getByText("Started 1, failed 1: worktree is in use")).toBeInTheDocument();
    expect(titles()).toEqual(["t3", "t1"]);
    expect(screen.getByText("1 selected")).toBeInTheDocument();
  });

  it("deletes after a question", async () => {
    await open();
    await select("t1", "t3");
    confirm.mockReturnValueOnce(false);
    await tap(button("Delete 2"));
    expect(writes(server)).toEqual([]);
    await tap(button("Delete 2"));
    expect(titles()).toEqual(["t2"]);
  });

  it("doesn't delete a selected task that has started in the meantime", async () => {
    // To cancel a running task stops its agent and removes its worktree.
    await open();
    await select("t1", "t2");
    tasks = tasks.filter((t) => t.id !== "t1");
    await server.push("task_update", { task_id: "t1", status: "EXECUTING" });
    await settle();
    await tap(button("Delete 1"));
    expect(confirm).toHaveBeenCalledWith("Delete 1 task?");
    expect(writes(server)).toEqual(["POST /api/v2/tasks/t2/cancel"]);
  });

  it("hands the selected ones to an agent that sorts them, and opens its chat", async () => {
    server.routes["POST /api/v2/tasks/batch-process"] = { agent_id: "a7" };
    await open();
    await select("t1", "t2");
    await tap(button("Tidy 2"));
    expect(server.asked("POST /api/v2/tasks/batch-process")[0].body.task_ids.sort()).toEqual(["t1", "t2"]);
    expect(where()).toBe("/agents/a7");
  });

  it("says why no agent sorts the inbox", async () => {
    server.routes["POST /api/v2/tasks/batch-process"] = () => { throw new Refused(400, "No inbox tasks to process"); };
    await open();
    await tap(button("Tidy up"));
    expect(screen.getByText("Couldn't tidy up: No inbox tasks to process")).toBeInTheDocument();
    expect(button("Tidy up")).toBeEnabled();
  });
});
