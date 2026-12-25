import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, screen } from "@testing-library/react";
import { Route, Routes } from "react-router-dom";
import { browser, button, buttons, fakeServer, longPress, openApp, Refused, settle, tap, type, where, writes } from "../lib/fakeServer.testutil";
import AgentsPage from "./AgentsPage";
import ProjectDetailPage from "./ProjectDetailPage";
import ProjectsPage from "./ProjectsPage";

const folder = (name, extra) => ({ name, display_name: name, active: true, agent_active: 0, agent_count: 2, last_activity: null, emoji: null, ...extra });
const agent = (id, extra) => ({
  id, name: `Agent ${id}`, project: "demo", status: "IDLE", unread_count: 0, last_message_preview: `words of ${id}`,
  created_at: "2026-01-01T10:00:00Z", ...extra,
});

let server, folders, agents, bookmarks;
const setFolder = (name, change) => { folders = folders.map((f) => (f.name === name ? { ...f, ...change } : f)); };
beforeEach(() => {
  browser();
  folders = [folder("demo"), folder("other")];
  agents = [agent("a1"), agent("a2", { status: "STOPPED" }), agent("b1", { project: "other" })];
  bookmarks = [];
  server = fakeServer({
    "GET /api/projects/folders": () => folders,
    "GET /api/agents": () => agents,
    "GET /api/projects/:name/bookmarks": () => bookmarks,
    "GET /api/projects/:name/file": { exists: false },
    "GET /api/projects/:name/refresh-claudemd/status": { status: "none" },
    "GET /api/projects/:name/summarize-progress/status": { status: "none" },
    "GET /api/projects/:name/dropbox/status": {},
    "GET /api/dropbox/status": {},
    "POST /api/projects": ({ body }) => setFolder(body.name, { active: true }),
    "POST /api/projects/:name/archive": ({ params }) => setFolder(params.name, { active: false }),
    "DELETE /api/projects/:name": ({ params }) => {
      folders = folders.filter((f) => f.name !== params.name);
      agents = agents.filter((a) => a.project !== params.name);
    },
    "PATCH /api/projects/:name/settings": ({ params, body }) => setFolder(params.name, body),
    "PUT /api/projects/:name/rename": ({ params, body }) => {
      setFolder(params.name, { name: body.new_name, display_name: body.display_name || body.new_name, former_names: [params.name] });
      agents = agents.map((a) => (a.project === params.name ? { ...a, project: body.new_name } : a));
    },
    "DELETE /api/agents/:id": ({ params }) => { agents = agents.map((a) => (a.id === params.id ? { ...a, status: "STOPPED" } : a)); },
  });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

// As in App.jsx, the lists are always there, and the agents page loads the agents for all.
const ROCKET = "\u{1F680}";
const theme = { theme: "dark", onToggleTheme: () => {} };
const App = () => (
  <>
    <div hidden><AgentsPage {...theme} isActive={false} /><ProjectsPage {...theme} isActive={false} /></div>
    <Routes>
      <Route path="/projects/:name" element={<ProjectDetailPage {...theme} />} />
      <Route path="*" element={null} />
    </Routes>
  </>
);
const open = (path = "/projects/demo") => openApp({ "/*": <App /> }, path);
const visible = (el) => !el.closest("[hidden]");
const names = () => [...document.querySelectorAll("[data-agent-id] h3")].filter(visible).map((h) => h.textContent);
const row = (id) => [...document.querySelectorAll(`[data-agent-id=${id}]`)].find(visible);
const heading = () => document.querySelector("h1[title='Double-tap to rename']");
const badge = () => heading().nextSibling.textContent;
const visibleButtons = (name) => buttons(name).filter(visible);
const lastButton = (name) => visibleButtons(name).at(-1);

describe("the agents of a project", () => {
  it("are only its own, first those that run", async () => {
    await open();
    expect(heading()).toHaveTextContent("demo");
    expect(names()).toEqual(["Agent a1"]);
    await tap(lastButton("Stopped1"));
    expect(names()).toEqual(["Agent a2"]);
  });

  it("include one that has just been started", async () => {
    await open();
    agents.push(agent("a9", { status: "STARTING" }));
    await server.push("agent_update", { agent_id: "a9", status: "STARTING", project: "demo", name: "Agent a9" });
    await settle();
    expect(names()).toContain("Agent a9");
  });

  it("can be stopped together, and the list follows", async () => {
    agents.push(agent("a3"));
    await open();
    await longPress(row("a1"));
    await tap(row("a3"));
    await tap(button("Stop 2"));
    expect(writes(server)).toEqual(["DELETE /api/agents/a1", "DELETE /api/agents/a3"]);
    expect(screen.getByText("Stopped 2 chats")).toBeInTheDocument();
    expect(names()).toEqual([]);
  });

  it("are found by a pattern, and messages and files only in this project", async () => {
    agents = [agent("a1", { name: "Parser v1" }), agent("a3", { name: "Lexer v2" })];
    server.routes["GET /api/messages/search"] = { total: 0, results: [] };
    server.routes["GET /api/projects/:name/search-files"] = { total_files: 1, name_matches: ["src/v1.py"], content_matches: [] };
    await open();
    await type([...document.querySelectorAll("input[type=search]")].find(visible), "par*1");
    expect(names()).toEqual(["Parser v1"]);
    await settle(300);
    expect(server.asked("GET /api/messages/search")[0].query).toMatchObject({ q: "par*1", project: "demo" });
    expect(screen.getByText("v1.py")).toBeInTheDocument();
  });

  it("don't seem to have no messages and files when these couldn't be searched", async () => {
    for (const route of ["GET /api/messages/search", "GET /api/projects/:name/search-files"]) server.routes[route] = () => { throw new Refused(500, "Database is locked"); };
    await open();
    await type([...document.querySelectorAll("input[type=search]")].find(visible), "par");
    await settle(300);
    expect(screen.getByText("Couldn't search the messages: Database is locked")).toBeInTheDocument();
    expect(screen.getByText("Couldn't search the files: Database is locked")).toBeInTheDocument();
  });
});

describe("Dropbox sync", () => {
  const toggle = () => screen.queryByText("Dropbox sync").parentElement.parentElement.querySelector("[role=switch]");

  it("isn't shown as off when it couldn't be loaded, and has its switch after Retry", async () => {
    server.routes["GET /api/projects/:name/dropbox/status"] = () => { throw new Refused(500, "Database is locked"); };
    await open();
    expect(screen.getByText("Couldn't load this setting: Database is locked")).toBeInTheDocument();
    expect(toggle()).toBeNull();
    server.routes["GET /api/projects/:name/dropbox/status"] = { linked: true, enabled: true, files_synced: 12 };
    await tap(button("Retry"));
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    server.routes["GET /api/projects/:name/dropbox/status"] = () => { throw new Refused(500, "Database is locked"); };
    await server.push("dropbox_update", {});
    await settle();
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  // Tailwind's space-y gives a margin to every child, also to one that covers the window.
  it("opens its dialogs outside the rows with gaps, so that they cover the window to its end", async () => {
    server.routes["GET /api/projects/:name/dropbox/status"] = { linked: false, enabled: false, link_mode: "none" };
    await open();
    await tap(toggle());
    const dialog = screen.getByText("Dropbox app key missing").closest(".fixed");
    expect(dialog).toHaveClass("inset-0");
    expect(dialog.parentElement.className).not.toMatch(/space-y/);
  });
});

describe("the project itself", () => {
  it("opens the list if there is no such project", async () => {
    await open("/projects/typo");
    expect(where()).toBe("/projects");
  });

  it("stays open while the server can't be reached", async () => {
    server.routes["GET /api/projects/folders"] = () => { throw new Refused(500, "no"); };
    await open();
    expect(where()).toBe("/projects/demo");
  });

  it("says why it can't be shown, and opens after a retry", async () => {
    const working = server.routes["GET /api/projects/folders"];
    server.routes["GET /api/projects/folders"] = () => { throw new Refused(500, "Database is locked"); };
    await open();
    expect(screen.getByText("Couldn't load the project: Database is locked")).toBeVisible();
    server.routes["GET /api/projects/folders"] = working;
    await tap(visibleButtons("Retry")[0]);
    expect(heading()).toHaveTextContent("demo");
  });

  const rename = async (to) => {
    await act(async () => fireEvent.doubleClick(heading()));
    await type(document.querySelector("input[maxlength='100']"), to);
    await act(async () => fireEvent.keyDown(document.querySelector("input[maxlength='100']"), { key: "Enter" }));
  };

  const withFolder = () => tap(screen.getByLabelText("Rename the folder, too"));

  it("is renamed after a question, and nothing else changes", async () => {
    await open();
    await rename("My Demo");
    expect(writes(server)).toEqual([]);
    await tap(button("Rename"));
    expect(writes(server)).toEqual(["PATCH /api/projects/demo/settings"]);
    expect(server.asked("PATCH /api/projects/demo/settings")[0].body).toEqual({ display_name: "My Demo" });
    expect(where()).toBe("/projects/demo");
    expect(heading()).toHaveTextContent("My Demo");
    expect(names()).toEqual(["Agent a1"]);
    const inOtherLists = [...document.querySelectorAll("[data-agent-id=a1] [title]")].map((el) => el.textContent);
    expect(inOtherLists).toContain("My Demo");
  });

  it("can have a name that no folder can have", async () => {
    await open();
    await rename("我的项目");
    expect(screen.queryByLabelText("Rename the folder, too")).toBeNull();
    await tap(button("Rename"));
    expect(heading()).toHaveTextContent("我的项目");
  });

  it("takes its folder along if asked to, and stays open under its new name", async () => {
    localStorage.setItem("projects-custom-order", JSON.stringify(["other", "demo"]));
    await open();
    await rename("My Demo");
    await withFolder();
    expect(writes(server)).toEqual([]);
    await tap(button("Rename"));
    expect(server.asked("PUT /api/projects/demo/rename")[0].body).toEqual({ new_name: "my-demo", display_name: "My Demo" });
    expect(where()).toBe("/projects/my-demo");
    expect(heading()).toHaveTextContent("My Demo");
    expect(names()).toEqual(["Agent a1"]);
    expect(JSON.parse(localStorage.getItem("projects-custom-order"))).toEqual(["other", "my-demo"]);
  });

  it("keeps its settings and the draft of a task when its folder is renamed", async () => {
    localStorage.setItem("pref:generateSummary:demo", "true");
    localStorage.setItem("draft:new-task:project", "demo");
    await open();
    await tap(lastButton("Stopped1"));
    await rename("My Demo");
    await withFolder();
    await tap(button("Rename"));
    expect(names()).toEqual(["Agent a2"]); // still the stopped ones
    expect(localStorage.getItem("pref:generateSummary:my-demo")).toBe("true");
    expect(localStorage.getItem("draft:new-task:project")).toBe("my-demo");
  });

  it("opens at an address with its former name", async () => {
    setFolder("demo", { former_names: ["trial"] });
    await open("/projects/trial");
    expect(where()).toBe("/projects/demo");
    expect(heading()).toHaveTextContent("demo");
    expect(localStorage.getItem("lastViewed:projects")).toBe("demo");
  });

  it("isn't found at an address that never was one", async () => {
    await open("/projects/never");
    expect(where()).toBe("/projects");
  });

  it.each([
    ["PATCH /api/projects/:name/settings", async () => {}],
    ["PUT /api/projects/:name/rename", withFolder],
  ])("keeps its name if the server refuses, and says why: %s", async (route, choose) => {
    server.routes[route] = () => { throw new Refused(409, "Stop its agents first"); };
    await open();
    await rename("New");
    await choose();
    await tap(button("Rename"));
    expect(screen.getByText("Couldn't rename: Stop its agents first")).toBeInTheDocument();
    expect(where()).toBe("/projects/demo");
    expect(heading()).toHaveTextContent("demo");
  });

  it("shows a new icon once it is saved", async () => {
    const icon = () => button("Change project icon").querySelector("[title]")?.title;
    const choose = async () => {
      await tap(button("Change project icon"));
      await type([...document.querySelectorAll("input[placeholder='Search…']")].at(-1), "rocket"); // the lists have one, too
      await tap(button(ROCKET));
    };
    setFolder("demo", { emoji: null });
    server.routes["PATCH /api/projects/:name/settings"] = () => { throw new Refused(500, "disk is full"); };
    await open();
    const before = icon();
    await choose();
    expect(screen.getByText("disk is full")).toBeInTheDocument();
    expect(icon()).toBe(before);

    server.routes["PATCH /api/projects/:name/settings"] = ({ params, body }) => setFolder(params.name, body);
    await choose();
    expect(icon()).toBe(ROCKET);
    await tap(button("Change project icon"));
    await tap(button("Reset"));
    expect(icon()).toBe(before);
  });

  it("shows at once that it is archived or active again", async () => {
    await open();
    await tap(button("Archive"));
    expect(badge()).toBe("Archived");
    await tap(visibleButtons("Unarchive")[0]);
    expect(badge()).toBe("Active");
    expect(button("Archive")).toBeInTheDocument();
  });

  it.each([
    ["Can't archive demo yet, it has agents that aren't stopped: Parser", "Can't archive demo yet, it has agents that aren't stopped: Parser"],
    ["Database is locked", "Couldn't archive: Database is locked"],
  ])("says only once that it can't be archived: %s", async (reason, message) => {
    server.routes["POST /api/projects/:name/archive"] = () => { throw new Refused(409, reason); };
    await open();
    await tap(button("Archive"));
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(badge()).toBe("Active");
  });

  it("is deleted after a question, and the lists of projects and agents follow at once", async () => {
    const listed = (attribute) => [...document.querySelectorAll(`[hidden] [${attribute}]`)].map((el) => el.getAttribute(attribute));
    await open();
    await tap(button("Delete"));
    expect(writes(server)).toEqual([]);
    await tap(lastButton("Delete"));
    expect(writes(server)).toEqual(["DELETE /api/projects/demo"]);
    expect(where()).toBe("/projects");
    expect(listed("data-project-name")).toEqual(["other"]);
    expect(listed("data-agent-id")).toEqual(["b1"]);
  });

  it.each([["demo", "to Trash, where"], ["My Demo", 'to Trash as "demo", where']])("says where %s will be found", async (shown, text) => {
    setFolder("demo", { display_name: shown });
    await open();
    await tap(button("Delete"));
    expect(document.body).toHaveTextContent(`Delete "${shown}"?`);
    expect(document.body).toHaveTextContent(`The files go ${text} you can get them back.`);
  });

  it("says why it could not be deleted", async () => {
    server.routes["DELETE /api/projects/:name"] = () => { throw new Refused(409, "1 agent is running"); };
    await open();
    await tap(button("Delete"));
    await tap(lastButton("Delete"));
    expect(screen.getByText("Couldn't delete: 1 agent is running")).toBeInTheDocument();
    expect(where()).toBe("/projects/demo");
  });
});

describe("while the server fails", () => {
  const locked = () => { throw new Refused(500, "Database is locked"); };

  it("the chats aren't called missing, and come after Retry", async () => {
    server.routes["GET /api/agents"] = locked;
    await open();
    const [message] = screen.getAllByText("Couldn't load the chats: Database is locked").filter(visible);
    expect(message).toBeInTheDocument();
    const [all] = screen.getAllByText("All").filter(visible);
    expect(all).toHaveTextContent(/^All$/); // not "All 0"
    server.routes["GET /api/agents"] = () => agents;
    await tap(visibleButtons("Retry")[0]);
    expect(names()).toEqual(["Agent a1"]);
    expect(message).not.toBeInTheDocument();
    expect(all).toHaveTextContent("All2");
  });

  it("the bookmarks aren't called missing, and come after Retry", async () => {
    server.routes["GET /api/projects/:name/bookmarks"] = locked;
    await open();
    expect(screen.getByText("Couldn't load the bookmarks: Database is locked")).toBeInTheDocument();
    expect(screen.queryByText("No bookmarks yet")).toBeNull();
    server.routes["GET /api/projects/:name/bookmarks"] = [];
    await tap(visibleButtons("Retry")[0]);
    expect(screen.getByText("No bookmarks yet")).toBeInTheDocument();
  });

  it("the graph comes after Retry, and then stays", async () => {
    server.routes["GET /api/projects/:name/agents"] = locked;
    await open();
    await tap(lastButton("Graph"));
    expect(screen.getByText("Couldn't load the graph: Database is locked")).toBeInTheDocument();
    server.routes["GET /api/projects/:name/agents"] = () => agents.filter((a) => a.project === "demo");
    await tap(visibleButtons("Retry")[0]);
    expect(screen.getByText("2 chats")).toBeInTheDocument();
    server.routes["GET /api/projects/:name/agents"] = locked;
    await settle(5000);
    expect(screen.getByText("2 chats")).toBeInTheDocument();
  });

  it("the page keeps the bookmarks that it has", async () => {
    bookmarks = [{ message_id: "m1", agent_id: "a1", body: "the answer", kind: "message", created_at: "2026-01-01T10:00:00Z" }];
    await open();
    server.routes["GET /api/projects/:name/bookmarks"] = locked;
    await server.push("project_update", { name: "demo" });
    await settle();
    expect(server.asked("GET /api/projects/demo/bookmarks").length).toBeGreaterThan(1);
    expect(screen.getByText("the answer")).toBeInTheDocument();
  });
});

describe("a bookmark that is taken away", () => {
  beforeEach(() => {
    bookmarks = [{ message_id: "m1", agent_id: "a1", agent_name: "Agent a1", content: "the answer", created_at: "2026-01-01T10:00:00Z", bookmarked_at: "2026-01-01T10:00:00Z" }];
    server.routes["DELETE /api/projects/:name/messages/:id/bookmark"] = {};
  });
  const mark = () => [...document.querySelectorAll("[title]")].find((el) => /bookmark/i.test(el.title) && visible(el));

  it("goes to the server only when the page is left", async () => {
    await open();
    await tap(mark());
    expect(writes(server)).toEqual([]);
    await tap(row("a1"));
    expect(writes(server)).toEqual(["DELETE /api/projects/demo/messages/m1/bookmark"]);
  });
});

describe("the update of CLAUDE.md", () => {
  it("is offered for review when it is ready", async () => {
    let status = { status: "none" };
    server.routes["GET /api/projects/:name/refresh-claudemd/status"] = () => status;
    server.routes["POST /api/projects/:name/refresh-claudemd"] = () => { status = { status: "running" }; };
    await open();
    await tap(button("Update"));
    await settle(2000);
    expect(button("Analyzing…")).toBeDisabled();
    status = { status: "complete", data: {} };
    await settle(2000);
    expect(button(/See changes/)).toBeEnabled();
  });

  const PROPOSAL = {
    status: "complete", data: { current: "old", proposed: "new", hunks: [{ id: 0, header: "@@ -1 +1 @@", lines: [{ type: "removed", content: "old" }, { type: "added", content: "new" }] }], message: null, is_new: false },
  };

  it("doesn't lose the edited text on the way back to the list of changes", async () => {
    server.routes["GET /api/projects/:name/refresh-claudemd/status"] = PROPOSAL;
    confirm.mockReturnValue(false);
    await open();
    await tap(button(/See changes/));
    await tap(button(/Apply selected/));
    await type(screen.getByRole("textbox", { name: "CLAUDE.md" }), "my own words");
    await tap(button("Back to the changes")); // may ask, or keep the text for the next time
    if (buttons(/Apply selected/).length) await tap(button(/Apply selected/));
    expect(screen.getByRole("textbox", { name: "CLAUDE.md" })).toHaveValue("my own words");
  });

  it("keeps the edited text open if it can't be applied", async () => {
    server.routes["GET /api/projects/:name/refresh-claudemd/status"] = PROPOSAL;
    server.routes["POST /api/projects/:name/apply-claudemd"] = () => { throw new Refused(409, "CLAUDE.md has changed"); };
    await open();
    await tap(button(/See changes/));
    await tap(button(/Apply selected/));
    await type(screen.getByRole("textbox", { name: "CLAUDE.md" }), "my own words");
    await tap(button("Apply"));
    expect(screen.getByText(/Couldn't save: CLAUDE.md has changed/)).toBeInTheDocument();
    expect(screen.getByDisplayValue("my own words")).toBeInTheDocument();
  });

  it("says why it failed and can be tried again", async () => {
    server.routes["POST /api/projects/:name/refresh-claudemd"] = { status: "running" };
    server.routes["GET /api/projects/:name/refresh-claudemd/status"] = { status: "error", message: "No credit left" };
    await open();
    await tap(button("Update"));
    await settle(2000);
    expect(screen.getByText("No credit left")).toBeInTheDocument();
    expect(button("Update")).toBeEnabled();
  });
});
