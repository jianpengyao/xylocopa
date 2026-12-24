import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "@testing-library/react";
import { browser, button, buttons, fakeServer, openApp, settle, tap, where } from "../lib/fakeServer.testutil";

// What a pane shows is not the point here, only which page is in which pane.
const page = vi.hoisted(() => (name) => async () => {
  const { useParams } = await import("react-router-dom");
  return { default: function Page() { return <p data-page>{[name, ...Object.values(useParams())].join(" ")}</p>; } };
});
// Here, unlike in the built app, the two names are two copies of the router.
vi.mock("react-router", () => import("react-router-dom"));
vi.mock("./AgentsPage", page("agents"));
vi.mock("./AgentChatPage", page("chat"));
vi.mock("./ProjectsPage", page("projects"));
vi.mock("./ProjectDetailPage", page("project"));
vi.mock("./TasksPage", page("inbox"));
vi.mock("./GitPage", page("git"));

import SplitScreenPage from "./SplitScreenPage";

const screenWidth = (px) => vi.stubGlobal("innerWidth", px);
beforeEach(() => { browser(); fakeServer(); screenWidth(1600); });
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const open = async () => {
  const view = await openApp({ "/split": <SplitScreenPage />, "/projects": <p>left</p> }, "/split");
  await vi.waitFor(async () => { await settle(); expect(panes()).not.toContain(undefined); });
  return view;
};
/** The pages are loaded when a pane first shows them, so this may take a moment. */
const expectPanes = (...pages) => vi.waitFor(async () => { await settle(); expect(panes()).toEqual(pages); }, 5000);
const panes = () => [...document.querySelectorAll(".split-pane")].map((p) => p.querySelector("[data-page]")?.textContent);
const go = (pane, tab) => tap([...document.querySelectorAll(".split-pane")][pane].querySelector(`a[href="${tab}"]`));
const notification = async (url) => {
  await act(async () => window.dispatchEvent(new CustomEvent("split-navigate", { detail: { url } })));
  await settle();
};
const saved = (...paths) => localStorage.setItem("td:split-panes", JSON.stringify(paths));

describe("SplitScreenPage", () => {
  it("opens with the panes of the last visit", async () => {
    const first = await open();
    await expectPanes("agents", "agents");
    await go(1, "/tasks");
    await notification("/agents/a1");
    await expectPanes("chat a1", "inbox");
    first.unmount();
    await open();
    await expectPanes("chat a1", "inbox");
  });

  it("keeps every pane where it is when a layout with more or fewer is chosen, also after a reload", async () => {
    const first = await open();
    await go(0, "/tasks");
    await go(1, "/git");
    await tap(button("3 Columns"));
    await expectPanes("inbox", "git", "agents");
    first.unmount();
    const second = await open();
    await expectPanes("inbox", "git", "agents");
    await tap(button("2 Rows"));
    second.unmount();
    await open();
    await expectPanes("inbox", "git");
  });

  it("shows the agent of a notification in a pane that has no chat", async () => {
    saved("/agents/a1", "/git");
    await open();
    await notification("/agents/a2");
    await expectPanes("chat a1", "chat a2");
  });

  it("points at the pane that already shows the agent, also after another layout was chosen", async () => {
    await open();
    await go(0, "/git");
    await go(1, "/tasks");
    await notification("/agents/a1");
    await tap(button("3 Columns"));
    await notification("/agents/a1");
    await expectPanes("chat a1", "inbox", "agents");
    expect(document.querySelector(".animate-pane-highlight")).toHaveTextContent("chat a1");
  });

  it("has two panes and no choice of layouts on a phone", async () => {
    localStorage.setItem("td:split-layout", "2x2");
    screenWidth(400);
    await open();
    expect(panes()).toHaveLength(2);
    expect(buttons("2 Columns")).toEqual([]);
  });

  it("opens the last project of the same pane with the tab Projects, and its list with a second tap", async () => {
    saved("/projects/one", "/projects/two");
    await open();
    await go(1, "/tasks");
    await go(1, "/projects");
    await expectPanes("project one", "project two");
    await go(1, "/projects");
    await expectPanes("project one", "projects");
    expect(where()).toBe("/split");
  });

  it("says in a pane that its address has no page, with a way to the chats", async () => {
    saved("/nowhere", "/git");
    await openApp({ "/split": <SplitScreenPage /> }, "/split");
    await expectPanes(undefined, "git");
    expect(document.querySelector(".split-pane")).toHaveTextContent("There's no page at this address.");
    await tap(document.querySelector(".split-pane a.underline"));
    await expectPanes("agents", "git");
    expect(where()).toBe("/split");
  });

  it("starts with the usual panes if what was saved is unreadable", async () => {
    localStorage.setItem("td:split-panes", "[");
    await open();
    await expectPanes("agents", "agents");
  });
});
