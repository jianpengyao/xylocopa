import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../contexts/ToastContext";
import { createTaskV2, dispatchTask, fetchProjects, uploadFile } from "../lib/api";
import NewTaskPage from "./NewTaskPage";

vi.mock("../lib/api", () => ({
  createTaskV2: vi.fn(),
  dispatchTask: vi.fn(),
  uploadFile: vi.fn(),
  generateWorktreeName: vi.fn(),
  fetchProjects: vi.fn().mockResolvedValue([]),
  getMediaToken: () => null,
}));
vi.mock("../hooks/useVoiceRecorder", () => ({ default: () => ({ toggleRecording: () => {} }) }));

const closed = vi.fn();
let app;

// The sheet over a page, as the app shows it; closing takes it away.
const App = ({ open }) => (
  <MemoryRouter initialEntries={["/agents"]}>
    <ToastProvider>{open && <NewTaskPage onClose={closed} contextPath="/agents" />}</ToastProvider>
  </MemoryRouter>
);
async function openSheet() {
  app.rerender(<App open />);
  await act(async () => vi.advanceTimersByTime(50));
}
/** Let the sheet slide out, if it was told to close. */
async function wait() {
  await act(async () => vi.advanceTimersByTime(300));
  if (closed.mock.calls.length) app.rerender(<App open={false} />);
  closed.mockClear();
}
const isOpen = () => !!text();
const text = () => screen.queryByPlaceholderText("What should get done?");
const type = (value) => act(async () => fireEvent.change(text(), { target: { value } }));
const click = (element) => act(async () => fireEvent.click(element));
const launch = () => click(screen.getByTitle(/^Start now/));
const saveButton = () => screen.getByTitle("Save for later");
const tapBeside = () => click(document.querySelector("[data-overlay] > div"));
const attach = (name, type = "text/plain") => act(async () => {
  fireEvent.change(document.querySelector("input[type=file]"), { target: { files: [new File(["x"], name, { type })] } });
});

/** A promise to answer later. */
function later() {
  const p = {};
  p.promise = new Promise((resolve, reject) => { Object.assign(p, { resolve, reject }); });
  return p;
}

beforeEach(async () => {
  vi.useFakeTimers();
  localStorage.clear();
  localStorage.setItem("draft:new-task:project", "demo");
  closed.mockReset();
  createTaskV2.mockReset().mockResolvedValue({ id: "T1" });
  dispatchTask.mockReset().mockResolvedValue({});
  uploadFile.mockReset().mockImplementation(async (file) => ({ path: `/u/${file.name}` }));
  vi.stubGlobal("confirm", vi.fn(() => true));
  app = render(<App open={false} />);
  await openSheet();
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("launching an agent from the New Task sheet", () => {
  it("creates and starts the task, and the next sheet is empty", async () => {
    await type("fix the login");
    await attach("a.txt");
    await launch();
    await wait();
    expect(isOpen()).toBe(false);
    expect(createTaskV2).toHaveBeenCalledWith(expect.objectContaining({
      description: "fix the login\n[Attached file: /u/a.txt]", project_name: "demo",
    }));
    expect(dispatchTask).toHaveBeenCalledWith("T1");
    await openSheet();
    expect(text()).toHaveValue("");
    expect(screen.queryByText("a.txt")).toBeNull();
  });

  it("brings the text and the files back if the server didn't take the task", async () => {
    createTaskV2.mockRejectedValueOnce(new Error("Failed to fetch"));
    await type("fix the login");
    await attach("a.txt");
    await launch();
    await wait();
    expect(isOpen()).toBe(false);
    expect(screen.getByText(/^Couldn't start: Failed to fetch/)).toHaveTextContent("when you tap +");

    await openSheet();
    expect(text()).toHaveValue("fix the login");
    expect(screen.getByText("a.txt")).toBeInTheDocument();
    await launch();
    await wait();
    expect(createTaskV2).toHaveBeenLastCalledWith(createTaskV2.mock.calls[0][0]);
    await openSheet();
    expect(text()).toHaveValue("");
  });

  it("brings the project back, too, if another one was chosen since", async () => {
    createTaskV2.mockRejectedValueOnce(new Error("Failed to fetch"));
    await type("fix the login");
    await launch();
    await wait();
    localStorage.setItem("draft:new-task:project", "other");
    await openSheet();
    expect(text()).toHaveValue("fix the login");
    await launch();
    expect(createTaskV2).toHaveBeenLastCalledWith(expect.objectContaining({ description: "fix the login", project_name: "demo" }));
  });

  it("brings them back also if the app was closed before the server answered", async () => {
    createTaskV2.mockReturnValue(new Promise(() => {}));
    await type("fix the login");
    await launch();
    app.unmount();

    vi.resetModules(); // a new page load
    const { default: Page } = await import("./NewTaskPage");
    const { ToastProvider: Toasts } = await import("../contexts/ToastContext");
    render(<MemoryRouter><Toasts><Page onClose={closed} /></Toasts></MemoryRouter>);
    expect(text()).toHaveValue("fix the login");
  });

  it("doesn't mix it with a new task that was begun meanwhile", async () => {
    const first = later();
    const second = later();
    createTaskV2.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    await type("first task");
    await launch();
    await wait();
    await openSheet();
    expect(text()).toHaveValue(""); // still on its way
    await type("second task");
    await launch();
    await wait();
    await openSheet();
    await type("third task");
    await act(async () => { first.reject(new Error("Failed to fetch")); second.reject(new Error("Failed to fetch")); });
    expect(text()).toHaveValue("third task");
    await click(saveButton());
    await wait();
    expect(createTaskV2).toHaveBeenLastCalledWith(expect.objectContaining({ description: "third task" }));

    for (const expected of ["first task", "second task", ""]) {
      await openSheet();
      expect(text()).toHaveValue(expected);
      if (expected) await click(saveButton());
      await wait();
    }
  });

  it("says that the task is in the inbox if only its start failed", async () => {
    dispatchTask.mockRejectedValue(new Error("Project is at capacity"));
    await type("fix the login");
    await launch();
    await wait();
    expect(screen.getByText(/^Couldn't start: Project is at capacity/)).toHaveTextContent("Inbox");
    await openSheet();
    expect(text()).toHaveValue("");
  });
});

describe("the project of a new task", () => {
  it("can be chosen after Retry if the projects couldn't be loaded", async () => {
    fetchProjects.mockRejectedValueOnce(new Error("Database is locked"));
    app.rerender(<App open={false} />);
    await openSheet();
    await click(screen.getByText("demo"));
    await act(async () => vi.advanceTimersByTime(50));
    expect(screen.getByText("Couldn't load the projects: Database is locked")).toBeInTheDocument();
    fetchProjects.mockResolvedValueOnce([{ name: "website", display_name: "website" }]);
    await click(screen.getByText("Retry"));
    await click(screen.getByText("website"));
    expect(localStorage.getItem("draft:new-task:project")).toBe("website");
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });
});

describe("saving while a file is still uploading", () => {
  let upload;
  beforeEach(() => {
    upload = later();
    uploadFile.mockReturnValue(upload.promise);
  });

  it("waits with the Save button, as with Launch", async () => {
    await type("look at this");
    await attach("a.png");
    expect(saveButton()).toBeDisabled();
    await act(async () => upload.resolve({ path: "/u/a.png" }));
    expect(saveButton()).toBeEnabled();
    await click(saveButton());
    expect(createTaskV2).toHaveBeenCalledWith(expect.objectContaining({
      description: "look at this\n[Attached file: /u/a.png]",
    }));
  });

  it("asks at a tap beside the sheet, also if there is nothing but the file", async () => {
    confirm.mockReturnValue(false);
    await attach("a.png");
    await tapBeside();
    await wait();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(isOpen()).toBe(true);
    await act(async () => upload.resolve({ path: "/u/a.png" }));
    await tapBeside();
    await wait();
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(createTaskV2).toHaveBeenCalledWith(expect.objectContaining({ description: "\n[Attached file: /u/a.png]" }));
  });

  it("lets the user go on without a file that doesn't arrive", async () => {
    await type("look at this");
    await attach("a.png");
    await tapBeside();
    await wait();
    expect(isOpen()).toBe(false);
    expect(createTaskV2).toHaveBeenCalledWith(expect.objectContaining({ description: "look at this" }));
  });
});
