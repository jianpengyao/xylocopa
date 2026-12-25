import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { browser, button, fakeServer, longPress, openApp, Refused, settle, tap, type, where, writes } from "../lib/fakeServer.testutil";
import NewPage from "./NewPage";
import ProjectsPage from "./ProjectsPage";
import TrashPage from "./TrashPage";

const folder = (name, extra) => ({ name, display_name: name, active: true, agent_active: 0, last_activity: null, emoji: null, ...extra });

let server, folders, trash;
beforeEach(() => {
  browser();
  folders = [folder("beta", { last_activity: "2026-01-02T10:00:00Z" }), folder("alpha", { last_activity: "2026-01-03T10:00:00Z" }),
    folder("old", { active: false })];
  trash = [];
  const setActive = (name, active) => {
    if (!folders.some((f) => f.name === name)) folders.push(folder(name));
    folders = folders.map((f) => (f.name === name ? { ...f, active } : f));
  };
  server = fakeServer({
    "GET /api/projects/folders": () => folders,
    "GET /api/projects/trash": () => trash,
    "POST /api/projects": ({ body }) => setActive(body.name, true),
    "POST /api/projects/scan": { added: [], scanned: 3 },
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const theme = { theme: "dark", onToggleTheme: () => {} };
const open = (path = "/projects") => openApp({
  "/projects": <ProjectsPage {...theme} />, "/projects/trash": <TrashPage {...theme} />,
  "/projects/:name": <p>the project</p>, "/new": <NewPage {...theme} />,
}, path);
const card = (name) => document.querySelector(`[data-project-name="${name}"]`);
const shown = () => [...document.querySelectorAll("[data-project-name]")]
  .filter((el) => !el.closest("[style*='display: none']")).map((el) => el.dataset.projectName);

describe("ProjectsPage", () => {
  it.each([["All3", 3], ["Active2", 2], ["Archived1", 1]])("shows under %s what its number counts", async (tab, count) => {
    await open();
    await tap(button(tab));
    expect(shown()).toHaveLength(count);
  });

  it.each([
    ["custom", ["alpha", "beta", "old"]],
    ["name-desc", ["old", "beta", "alpha"]],
    ["updated-new", ["alpha", "beta", "old"]],
    ["updated-old", ["beta", "alpha", "old"]],
  ])("sorts by %s, also at the next visit", async (order, names) => {
    const first = await open();
    await type(screen.getByRole("combobox"), order);
    expect(shown()).toEqual(names);
    first.unmount();
    await open();
    expect(shown()).toEqual(names);
  });

  it("keeps the user's own order when a project comes and another goes", async () => {
    localStorage.setItem("projects-custom-order", JSON.stringify(["old", "beta", "gone", "alpha"]));
    folders.push(folder("aaa"));
    await open();
    expect(shown()).toEqual(["old", "beta", "alpha", "aaa"]);
  });

  it("leaves a project in its place when its folder is renamed", async () => {
    localStorage.setItem("projects-custom-order", JSON.stringify(["old", "beta", "alpha"]));
    await open();
    folders = folders.map((f) => (f.name === "beta" ? { ...f, name: "zeta", display_name: "zeta", former_names: ["beta"] } : f));
    await server.push("project_update", { name: "zeta" });
    await settle();
    expect(shown()).toEqual(["old", "zeta", "alpha"]);
    expect(JSON.parse(localStorage.getItem("projects-custom-order"))).toEqual(["old", "zeta", "alpha"]);
  });

  it.each([
    ["the icon", { emoji: "🚀" }],
    ["the number of running agents", { agent_active: 4 }],
    ["the line about the last work", { resume_hint: "4 tests are left" }],
    ["the name", { display_name: "4 Beta" }],
  ])("shows %s that another device changes", async (what, change) => {
    await open();
    const before = card("beta").innerHTML;
    folders = folders.map((f) => (f.name === "beta" ? { ...f, ...change } : f));
    await server.push("project_update", { name: "beta" });
    await settle();
    expect(card("beta").innerHTML).not.toBe(before);
    if (!change.emoji) expect(card("beta")).toHaveTextContent("4");
  });

  it("opens the project that is tapped", async () => {
    await open();
    await tap(card("alpha"));
    expect(where()).toBe("/projects/alpha");
  });

  it("says so when the server can't be reached, and loads after Retry", async () => {
    server.routes["GET /api/projects/folders"] = () => { throw new Refused(500, "disk error"); };
    await open();
    expect(screen.getByText("Couldn't load the projects: disk error")).toBeInTheDocument();
    expect(screen.getByText("All")).toHaveTextContent(/^All$/); // not "All 0"
    server.routes["GET /api/projects/folders"] = () => folders;
    await tap(button("Retry"));
    expect(shown()).toHaveLength(3);
    expect(screen.getByText("All")).toHaveTextContent("All3");
  });

  it("keeps the projects while the server is away", async () => {
    await open();
    server.routes["GET /api/projects/folders"] = () => { throw new Refused(500, "disk error"); };
    await settle(10000);
    expect(screen.getByText("Couldn't load the projects: disk error")).toBeInTheDocument();
    expect(shown()).toHaveLength(3);
  });

  it("doesn't say that there was no viewing time when it doesn't know", async () => {
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue({ left: 100, width: 300 }); // jsdom has no layout
    server.routes["GET /api/stats/viewing/week"] = () => { throw new Refused(500, "disk error"); };
    await open();
    await tap(button("Viewing time"));
    expect(screen.getByText("Couldn't load the times: disk error")).toBeInTheDocument();
    expect(screen.queryByText(/No viewing time/)).toBeNull();
    server.routes["GET /api/stats/viewing/week"] = { days: [], projects: [], total_seconds: 0 };
    await tap(button("Retry"));
    expect(screen.getByText(/No viewing time/)).toBeInTheDocument();
  });

  it("names the projects that a scan finds", async () => {
    server.routes["POST /api/projects/scan"] = () => { folders.push(folder("found")); return { added: ["found"], scanned: 4 }; };
    await open();
    await tap(button("Refresh & scan"));
    // in a span: ToastContext turns only that white in the dark looks
    expect(screen.getByText("Added 1 project: found").matches(".toast-pill span")).toBe(true);
    expect(shown()).toContain("found");
  });

  it("says why a scan leaves a project out", async () => {
    server.routes["POST /api/projects/scan"] = { added: [], scanned: 3, refused: "Not added: kitchen. It belongs to another app." };
    await open();
    await tap(button("Refresh & scan"));
    expect(screen.getByText(/Not added: kitchen\. It belongs to another app\./)).toBeInTheDocument();
  });

  it("archives the selected projects after a question", async () => {
    server.routes["POST /api/projects/:name/archive"] = ({ params }) => { folders = folders.map((f) => (f.name === params.name ? { ...f, active: false } : f)); };
    await open();
    await longPress(card("alpha"));
    await tap(card("beta"));
    confirm.mockReturnValueOnce(false);
    await tap(button("Archive 2"));
    expect(writes(server)).toEqual([]);
    await tap(button("Archive 2"));
    expect(confirm).toHaveBeenCalledWith("Archive 2 projects?");
    expect(button("Archived3")).toBeInTheDocument();
    expect(screen.getByText("Archived 2 projects")).toBeInTheDocument();
  });

  it("offers to archive only active and to activate only archived projects", async () => {
    await open();
    await longPress(card("old"));
    expect(button("Archive")).toBeDisabled();
    await tap(button("Unarchive 1"));
    expect(button("Active3")).toBeInTheDocument();
    await longPress(card("old"));
    expect(button("Unarchive")).toBeDisabled();
  });
});

describe("NewPage", () => {
  const fill = async () => {
    await type(screen.getByPlaceholderText("my-project"), "My Tool!");
    await type(screen.getByPlaceholderText("What does this project do?"), " Sorts files. ");
  };

  it("creates the project and opens the list with it", async () => {
    await open("/new");
    expect(button("Create project")).toBeDisabled();
    await fill();
    await tap(button("Create project"));
    expect(server.asked("POST /api/projects")[0].body).toEqual({ name: "mytool", description: "Sorts files." });
    expect(where()).toBe("/projects");
  });

  it("says why it failed and keeps what was typed, also for the next visit", async () => {
    server.routes["POST /api/projects"] = () => { throw new Refused(409, "git clone failed"); };
    const first = await open("/new");
    await fill();
    await tap(button("Create project"));
    expect(screen.getByText("Couldn't create it: git clone failed")).toBeInTheDocument();
    expect(where()).toBe("/new");
    first.unmount();
    await open("/new");
    expect(screen.getByPlaceholderText("my-project")).toHaveValue("mytool");
    expect(screen.getByPlaceholderText("What does this project do?")).toHaveValue(" Sorts files. ");
  });
});

describe("TrashPage", () => {
  beforeEach(() => {
    trash = [{ name: "one" }, { name: "two" }, { name: "three" }];
    const remove = ({ params }) => {
      if (params.name === "two") throw new Refused(409, "a project two exists already");
      trash = trash.filter((f) => f.name !== params.name);
    };
    server.routes["POST /api/projects/trash/:name/restore"] = (request) => { remove(request); folders.push(folder(request.params.name)); };
    server.routes["DELETE /api/projects/trash/:name"] = remove;
  });
  const row = (name) => screen.getByRole("heading", { name });
  const inRow = (name, text) => [...row(name).closest("button").querySelectorAll("button")].find((b) => b.textContent === text);

  it("gives a project back, and the list has it at once", async () => {
    await open("/projects/trash");
    await tap(inRow("one", "Restore"));
    expect(screen.queryByText("one")).toBeNull();
    await tap(document.querySelector("svg path[d='M15 19l-7-7 7-7']").closest("button"));
    expect(where()).toBe("/projects");
    expect(shown()).toContain("one");
    expect(button("Deleted projects (2)")).toBeInTheDocument();
  });

  it("deletes for good only after a question", async () => {
    await open("/projects/trash");
    confirm.mockReturnValueOnce(false);
    await tap(inRow("one", "Delete"));
    expect(writes(server)).toEqual([]);
    await tap(inRow("one", "Delete"));
    expect(writes(server)).toEqual(["DELETE /api/projects/trash/one"]);
    expect(screen.queryByText("one")).toBeNull();
  });

  it("isn't called empty when it couldn't be loaded, and comes after Retry", async () => {
    server.routes["GET /api/projects/trash"] = () => { throw new Refused(500, "disk error"); };
    await open("/projects/trash");
    expect(screen.getByText("Couldn't load the Trash: disk error")).toBeInTheDocument();
    expect(screen.queryByText("Trash is empty")).toBeNull();
    server.routes["GET /api/projects/trash"] = () => trash;
    await tap(button("Retry"));
    expect(row("one")).toBeInTheDocument();
  });

  it("says why one couldn't be restored", async () => {
    await open("/projects/trash");
    await tap(inRow("two", "Restore"));
    expect(screen.getByText("a project two exists already")).toBeInTheDocument();
    expect(row("two")).toBeInTheDocument();
  });

  it.each([["Restore", "Restored"], ["Delete", "Deleted"]])("%s of several says how many failed", async (verb, done) => {
    await open("/projects/trash");
    await longPress(row("one"));
    await tap(button("Select all"));
    await tap(button(`${verb} 3`));
    expect(screen.getByText(`${done} 2, failed 1`)).toBeInTheDocument();
    expect(trash).toEqual([{ name: "two" }]);
  });
});
