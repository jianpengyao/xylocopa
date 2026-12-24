import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { browser, fakeServer, settle, tap, where } from "./lib/fakeServer.testutil";

// The frame of the app: which address shows which page. The pages themselves have their own tests.
const page = vi.hoisted(() => (name) => async () => {
  const { useParams } = await import("react-router-dom");
  return { default: function Page() { const { id, name: project } = useParams(); return <p data-page>{[name, id || project].filter(Boolean).join(" ")}</p>; } };
});
vi.mock("./pages/AgentsPage", page("chats"));
vi.mock("./pages/AgentChatPage", page("chat"));
vi.mock("./pages/ProjectsPage", page("projects"));
vi.mock("./pages/ProjectDetailPage", page("project"));
vi.mock("./pages/TasksPage", page("inbox"));
vi.mock("./pages/GitPage", page("git"));

import App from "./App";

beforeEach(() => {
  browser();
  fakeServer({ "POST /api/auth/check": { authenticated: true, auth_disabled: true } });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>;
}
/** The pages are loaded when they are first shown, so this may take a moment. */
async function open(path) {
  const view = render(<MemoryRouter initialEntries={[path]}><Where /><App /></MemoryRouter>);
  await vi.waitFor(async () => { await settle(); expect(document.querySelectorAll("[data-page]").length).toBeGreaterThan(3); }, 5000);
  return view;
}
const shown = () => [...document.querySelectorAll("[data-page]")].filter((el) => !el.closest("[data-page-hidden]")).map((el) => el.textContent);
const line = () => screen.queryByText("There's no page at this address.");
const resumeAt = () => localStorage.getItem("td:last-route");

describe("the address", () => {
  it("has a line and a way to the chats if there is no such page", async () => {
    await open("/nowhere");
    expect(line()).toBeInTheDocument();
    expect(shown()).toEqual([]);
    await tap(screen.getByText("Go to Chats"));
    expect(where()).toBe("/agents");
    expect(line()).toBeNull();
    expect(shown()).toEqual(["chats"]);
  });

  it.each([
    ["/projects", ["projects"]], ["/agents", ["chats"]], ["/agents/", ["chats"]], ["/tasks", ["inbox"]], ["/git", ["git"]],
    ["/projects/demo", ["project demo"]], ["/agents/a1", ["chat a1"]],
  ])("%s has its page, where the app opens the next time", async (path, pages) => {
    const first = await open(path);
    await vi.waitFor(async () => { await settle(); expect(shown()).toEqual(pages); }, 5000);
    expect(line()).toBeNull();
    first.unmount();
    await open("/");
    await vi.waitFor(async () => { await settle(); expect(shown()).toEqual(pages); }, 5000);
    expect(where()).toBe(path);
  });

  it("isn't where the app opens the next time if it has no page or is a form", async () => {
    (await open("/agents/a1")).unmount();
    for (const path of ["/nowhere", "/new"]) {
      (await open(path)).unmount();
      expect(resumeAt()).toBe("/agents/a1");
    }
  });
});
