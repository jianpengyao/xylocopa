import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  convertAndAdoptUnlinkedSession, createAgent, dispatchTask, divergeMessage, launchTmuxAgent, resumeAgent,
} from "../lib/api";
import { answerPrograms } from "../lib/projectPrograms";
import { ProjectProgramsHost } from "./ProjectProgramsSheet";

// The whole way from a launch call to the dialog and back, with a stand-in
// for the server: it refuses a launch until the project's programs are allowed.

const HOOK = { key: "a".repeat(32), title: "Hook on SessionStart", detail: "./setup.sh --all", file: ".claude/settings.json" };
const SERVER = { key: "b".repeat(32), title: "MCP server tools", detail: "npx -y tools", file: ".mcp.json" };

let needed;     // project → programs its launch needs
let allowed;    // keys
let launches;   // launch requests, refused ones included
let refuseAllow;

const res = (status, body) => ({ status, ok: status < 300, headers: new Headers(), json: async () => body });

beforeEach(() => {
  needed = { demo: [HOOK, SERVER] };
  allowed = new Set();
  launches = [];
  refuseAllow = null;
  vi.stubGlobal("fetch", vi.fn(async (url, opts = {}) => {
    const allow = url.match(/^\/api\/projects\/([^/]+)\/allow-programs$/);
    if (allow) {
      if (refuseAllow) return res(500, { detail: refuseAllow });
      JSON.parse(opts.body).keys.forEach((k) => allowed.add(k));
      return res(200, { ok: true });
    }
    launches.push(url);
    const project = (opts.body && JSON.parse(opts.body).project) || "demo";
    const programs = needed[project].filter((p) => !allowed.has(p.key));
    if (programs.length === 0) return res(200, { id: `agent in ${project}` });
    return res(409, { detail: { reason: "programs_not_allowed", message: "Not started: allow it first.", project, programs } });
  }));
  render(<ProjectProgramsHost />);
});

afterEach(() => {
  answerPrograms(false);
  vi.unstubAllGlobals();
});

const allowButton = () => screen.findByRole("button", { name: "Allow and start" });
const noDialog = () => waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

describe("ProjectProgramsSheet", () => {
  it.each([
    ["createAgent", () => createAgent({ project: "demo" })],
    ["launchTmuxAgent", () => launchTmuxAgent({ project: "demo" })],
    ["divergeMessage", () => divergeMessage("a1", "m1", {})],
    ["convertAndAdoptUnlinkedSession", () => convertAndAdoptUnlinkedSession("s1", {})],
    ["resumeAgent", () => resumeAgent("a1", { mode: "tmux" })],
    ["dispatchTask", () => dispatchTask("t1")],
  ])("%s asks, and launches once the programs are allowed", async (_name, start) => {
    const started = start();
    const button = await allowButton();
    for (const text of ["Allow programs from demo?", HOOK.title, HOOK.detail, HOOK.file, SERVER.title, SERVER.detail, SERVER.file]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(launches).toHaveLength(1);

    fireEvent.click(button);
    await expect(started).resolves.toEqual({ id: "agent in demo" });
    expect([...allowed]).toEqual([HOOK.key, SERVER.key]);
    expect(launches).toEqual([launches[0], launches[0]]);
    await noDialog();
  });

  it.each([
    ["Cancel", () => fireEvent.click(screen.getByRole("button", { name: "Cancel" }))],
    ["Escape", () => fireEvent.keyDown(window, { key: "Escape" })],
  ])("%s allows nothing and fails the launch with the server's message", async (_name, cancel) => {
    const failed = expect(launchTmuxAgent({ project: "demo" })).rejects.toThrow("Not started: allow it first.");
    await allowButton();
    cancel();
    await failed;
    expect(allowed.size).toBe(0);
    expect(launches).toHaveLength(1);
    await noDialog();
  });

  it("asks once for several launches of a project, and separately for each project", async () => {
    needed.other = [SERVER];
    const started = Promise.all(["demo", "demo", "other", "demo"].map((project) => launchTmuxAgent({ project })));
    fireEvent.click(await allowButton());
    // The other project's list came before SERVER was allowed, so it still asks.
    await screen.findByText("Allow programs from other?");
    fireEvent.click(await allowButton());
    expect((await started).map((a) => a.id)).toEqual(["agent in demo", "agent in demo", "agent in other", "agent in demo"]);
    await noDialog();
  });

  it("asks again about programs that were not on the list", async () => {
    needed.demo = [HOOK];
    const started = launchTmuxAgent({ project: "demo" });
    const button = await allowButton();
    needed.demo = [HOOK, SERVER];
    fireEvent.click(button);
    await screen.findByText(SERVER.title);
    expect(screen.queryByText(HOOK.title)).toBeNull();
    expect([...allowed]).toEqual([HOOK.key]);
    fireEvent.click(await allowButton());
    await expect(started).resolves.toBeTruthy();
  });

  it("stays open when the permission could not be saved", async () => {
    refuseAllow = "Database is locked";
    const started = launchTmuxAgent({ project: "demo" });
    fireEvent.click(await allowButton());
    await screen.findByText("Database is locked");
    expect(launches).toHaveLength(1);
    refuseAllow = null;
    fireEvent.click(await allowButton());
    await expect(started).resolves.toBeTruthy();
  });

  it("leaves other refusals alone", async () => {
    fetch.mockImplementation(async () => res(409, { detail: "Task status changed concurrently" }));
    await expect(dispatchTask("t1")).rejects.toThrow("Task status changed concurrently");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
