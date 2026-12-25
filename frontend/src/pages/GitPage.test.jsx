import { Fragment } from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ToastProvider } from "../contexts/ToastContext";
import { FoldersProvider } from "../contexts/FoldersContext";
import { MonitorProvider } from "../contexts/MonitorContext";
import GitPage from "./GitPage";

// --- Mock navigate ---
const mockNavigate = vi.fn();
vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual("react-router-dom");
  return { ...actual, useNavigate: () => mockNavigate };
});

// --- Mock API ---
vi.mock("../lib/api", () => ({
  fetchProjects: vi.fn(),
  fetchGitLog: vi.fn(),
  fetchGitBranches: vi.fn(),
  fetchGitStatus: vi.fn(),
  fetchGitWorktrees: vi.fn(),
  checkoutBranch: vi.fn(),
  createAgent: vi.fn(),
  launchTmuxAgent: vi.fn(),
  // MonitorProvider deps (called on mount; resolved values are unused by GitPage tests)
  fetchHealth: vi.fn().mockResolvedValue({}),
  fetchAgents: vi.fn().mockResolvedValue([]),
  fetchSystemStats: vi.fn().mockResolvedValue({}),
  fetchStorageStats: vi.fn().mockResolvedValue({}),
  fetchTokenUsage: vi.fn().mockResolvedValue({}),
  fetchTaskCounts: vi.fn().mockResolvedValue({}),
  // FoldersProvider
  fetchAllFolders: vi.fn(),
  fetchTrashFolders: vi.fn().mockResolvedValue([]),
  clog: vi.fn(),
}));

import {
  fetchAllFolders,
  fetchProjects,
  fetchGitLog,
  fetchGitBranches,
  fetchGitStatus,
  fetchGitWorktrees,
  checkoutBranch,
  createAgent,
  launchTmuxAgent,
} from "../lib/api";

// --- Helpers ---
function renderGitPage(Provider = Fragment) {
  return render(
    <MemoryRouter>
      <MonitorProvider>
        <ToastProvider>
          <Provider><GitPage theme="dark" onToggleTheme={() => {}} /></Provider>
        </ToastProvider>
      </MonitorProvider>
    </MemoryRouter>
  );
}

const MOCK_PROJECTS = [
  { name: "my-project", display_name: "My Project" },
  { name: "other", display_name: "Other" },
];

const MOCK_COMMITS = [
  { hash: "abc1234567", message: "Initial commit", author: "dev", date: new Date().toISOString() },
];

const MOCK_BRANCHES = [
  { name: "main", current: true },
  { name: "feature-x", current: false },
];

const MOCK_STATUS_CLEAN = { branch: "main", clean: true, staged: [], unstaged: [], untracked: [] };

const MOCK_WORKTREES_SINGLE = [
  { path: "/home/user/project", branch: "main", commit: "abc1234", detached: false },
];

const MOCK_WORKTREES_MULTI = [
  { path: "/home/user/project", branch: "main", commit: "abc1234", detached: false },
  { path: "/home/user/.claude/worktrees/feat-a", branch: "feat-a", commit: "def5678", detached: false },
  { path: "/home/user/.claude/worktrees/feat-b", branch: "feat-b", commit: "ghi9012", detached: false },
];

function setupMocks({ worktrees = MOCK_WORKTREES_SINGLE, branches = MOCK_BRANCHES } = {}) {
  fetchProjects.mockResolvedValue(MOCK_PROJECTS);
  fetchGitLog.mockResolvedValue(MOCK_COMMITS);
  fetchGitBranches.mockResolvedValue(branches);
  fetchGitStatus.mockResolvedValue(MOCK_STATUS_CLEAN);
  fetchGitWorktrees.mockResolvedValue(worktrees);
  createAgent.mockResolvedValue({ id: "agent-123" });
  launchTmuxAgent.mockResolvedValue({ id: "agent-123" });
}

beforeEach(() => {
  vi.clearAllMocks();
  mockNavigate.mockClear();
});

describe("a project whose folder is renamed", () => {
  it("stays the chosen one under its new name", async () => {
    let folders = [{ name: "my-project", active: true }, { name: "other", active: true }];
    fetchAllFolders.mockImplementation(async () => folders);
    localStorage.setItem("draft:ui:git:project", JSON.stringify("other"));
    setupMocks();
    renderGitPage(FoldersProvider);
    await waitFor(() => expect(fetchGitLog).toHaveBeenLastCalledWith("other"));

    folders = [folders[0], { name: "another", active: true, former_names: ["other"] }];
    fetchProjects.mockResolvedValue([MOCK_PROJECTS[0], { name: "another", display_name: "Another" }]);
    window.dispatchEvent(new CustomEvent("projects-data-changed"));
    await waitFor(() => expect(fetchGitLog).toHaveBeenLastCalledWith("another"));
    expect(screen.getByRole("button", { name: "Another" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Other" })).toBeNull();
    expect(JSON.parse(localStorage.getItem("draft:ui:git:project"))).toBe("another");
    localStorage.removeItem("draft:ui:git:project");
  });
});

// =============================================================================
// Section ordering
// =============================================================================
describe("GitPage section ordering", () => {
  it("renders Worktrees section before Branches section", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Worktrees")).toBeInTheDocument();
      expect(screen.getByText("Branches")).toBeInTheDocument();
    });

    // Get all section headings in order
    const headings = screen.getAllByRole("heading", { level: 2 });
    const headingTexts = headings.map((h) => h.textContent.trim());

    const worktreeIdx = headingTexts.indexOf("Worktrees");
    const branchIdx = headingTexts.indexOf("Branches");
    expect(worktreeIdx).toBeLessThan(branchIdx);
  });

  it("renders sections in order: Worktrees, Branches, Status, Commit Log", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Commits")).toBeInTheDocument();
    });

    const headings = screen.getAllByRole("heading", { level: 2 });
    const headingTexts = headings.map((h) => h.textContent.trim());

    expect(headingTexts).toEqual(["Worktrees", "Branches", "Status", "Commits"]);
  });
});

// =============================================================================
// Merge all button visibility
// =============================================================================
describe("Merge all button visibility", () => {
  it("does NOT show Merge all when only main worktree exists", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_SINGLE });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Worktrees")).toBeInTheDocument();
    });

    expect(screen.queryByText("Merge all")).not.toBeInTheDocument();
  });

  it("shows Merge all when multiple worktrees exist", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });
  });

  it("does NOT show Merge all when worktrees array is empty", async () => {
    setupMocks({ worktrees: [] });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Worktrees")).toBeInTheDocument();
    });

    expect(screen.queryByText("Merge all")).not.toBeInTheDocument();
  });
});

// =============================================================================
// Merge all button behavior
// =============================================================================
describe("Merge all button behavior", () => {
  it("calls launchTmuxAgent with correct params on click", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Merge all"));

    await waitFor(() => {
      expect(launchTmuxAgent).toHaveBeenCalledTimes(1);
    });

    const call = launchTmuxAgent.mock.calls[0][0];
    expect(call.project).toBe("my-project");
    expect(call.mode).toBe("AUTO");
    expect(call.skip_permissions).toBe(true);
    expect(call.prompt).toContain("feat-a");
    expect(call.prompt).toContain("feat-b");
  });

  it("navigates to agent chat page after creating agent", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Merge all"));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/agents/agent-123", expect.objectContaining({ state: expect.any(Object) }));
    });
  });

  it("shows Creating… text while agent is being created", async () => {
    let resolveCreate;
    launchTmuxAgent.mockReturnValue(new Promise((r) => { resolveCreate = r; }));
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    // Override the launchTmuxAgent mock set by setupMocks
    launchTmuxAgent.mockReturnValue(new Promise((r) => { resolveCreate = r; }));

    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Merge all"));

    await waitFor(() => {
      expect(screen.getByText("Creating…")).toBeInTheDocument();
    });

    // Button should be disabled during loading
    const btn = screen.getByText("Creating…").closest("button");
    expect(btn).toBeDisabled();

    // Resolve and verify it returns to normal
    resolveCreate({ id: "agent-456" });
    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith("/agents/agent-456", expect.objectContaining({ state: expect.any(Object) }));
    });
  });

  it("shows error toast when launchTmuxAgent fails", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    launchTmuxAgent.mockRejectedValue(new Error("Server error"));

    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Merge all"));

    await waitFor(() => {
      expect(screen.getByText("Couldn't merge all: Server error")).toBeInTheDocument();
    });

    // Should NOT navigate
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  it("does not include main branch in the merge instruction", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("Merge all")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText("Merge all"));

    await waitFor(() => {
      expect(launchTmuxAgent).toHaveBeenCalledTimes(1);
    });

    const msg = launchTmuxAgent.mock.calls[0][0].prompt;
    // The branch list should be "feat-a, feat-b" — not include "main"
    expect(msg).toMatch(/branches to merge are: feat-a, feat-b/);
  });
});

// =============================================================================
// Worktree rendering
// =============================================================================
describe("Worktree rendering", () => {
  it("shows 'No additional worktrees' when only main exists", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_SINGLE });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("No worktrees.")).toBeInTheDocument();
    });
  });

  it("renders all worktrees with names and branches", async () => {
    setupMocks({ worktrees: MOCK_WORKTREES_MULTI });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("project")).toBeInTheDocument();
      // feat-a appears twice: once as folder name, once as branch badge
      expect(screen.getAllByText("feat-a").length).toBeGreaterThanOrEqual(1);
      expect(screen.getAllByText("feat-b").length).toBeGreaterThanOrEqual(1);
    });
  });

  it("shows detached badge for detached worktrees", async () => {
    const worktrees = [
      { path: "/home/user/project", branch: "main", commit: "abc", detached: false },
      { path: "/home/user/.claude/worktrees/fix", branch: null, commit: "xyz", detached: true },
    ];
    setupMocks({ worktrees });
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("detached")).toBeInTheDocument();
    });
  });
});

// =============================================================================
// Branch merge (spawns agent)
// =============================================================================
describe("Branch merge", () => {
  it("spawns an agent to merge branch on button click", async () => {
    setupMocks();
    renderGitPage();

    await waitFor(() => {
      expect(screen.getByText("feature-x")).toBeInTheDocument();
    });

    // Open the Merge… dropdown, then pick the first option
    const mergeBtn = screen.getAllByText("Merge…").find(
      (el) => el.tagName === "BUTTON"
    );
    fireEvent.click(mergeBtn);

    // Click the first dropdown option (merge branch → current)
    const menuItems = screen.getAllByRole("menuitem");
    fireEvent.click(menuItems[0]);

    await waitFor(() => {
      expect(launchTmuxAgent).toHaveBeenCalledTimes(1);
    });

    const call = launchTmuxAgent.mock.calls[0][0];
    expect(call.project).toBe("my-project");
    expect(call.mode).toBe("AUTO");
    expect(call.prompt).toContain("feature-x");
    expect(mockNavigate).toHaveBeenCalledWith("/agents/agent-123", expect.objectContaining({ state: expect.any(Object) }));
  });
});

// =============================================================================
// What the agents are told: other agents may work in the same folders
// =============================================================================
describe("Prompts that merge and delete", () => {
  const promptAfter = async (click, mocks) => {
    setupMocks(mocks);
    renderGitPage();
    await waitFor(() => expect(screen.getByText("feature-x")).toBeInTheDocument());
    await click();
    await waitFor(() => expect(launchTmuxAgent).toHaveBeenCalledTimes(1));
    return launchTmuxAgent.mock.calls[0][0].prompt;
  };
  const merge = (direction) => () => {
    fireEvent.click(screen.getAllByText("Merge…").find((el) => el.tagName === "BUTTON"));
    fireEvent.click(screen.getAllByRole("menuitem")[direction]);
  };
  const mergeAll = () => fireEvent.click(screen.getByText("Merge all"));
  const clean = () => {
    fireEvent.click(screen.getByText("Clean"));
    fireEvent.click(screen.getByText("feature-x"));
    fireEvent.click(screen.getByText("Confirm (1)"));
  };

  it.each([
    ["merge into the current branch", merge(0)],
    ["merge into another branch", merge(1)],
    ["Merge all", mergeAll, { worktrees: MOCK_WORKTREES_MULTI }],
    ["Clean", clean],
  ])("%s leaves the work of others alone", async (_, click, mocks) => {
    const prompt = await promptAfter(click, mocks);
    expect(prompt).toContain("leave uncommitted changes as they are");
    expect(prompt).not.toMatch(/git checkout|branch -D|use --force if/);
  });

  it("Clean deletes only what is merged", async () => {
    const prompt = await promptAfter(clean);
    expect(prompt).toContain("Branches to process: feature-x");
    expect(prompt).toContain("delete the branches whose commits are all in main. Keep the skipped ones");
  });

  // Not every remote is called origin
  const REMOTE = { branches: [MOCK_BRANCHES[0], { name: "lab/feature-x", current: false }, MOCK_BRANCHES[1]] };

  it("Clean asks before it deletes a branch on a remote", async () => {
    const prompt = await promptAfter(() => {
      fireEvent.click(screen.getByText("Clean"));
      fireEvent.click(screen.getByText("lab/feature-x"));
      fireEvent.click(screen.getByText("Confirm (1)"));
    }, REMOTE);
    expect(prompt).toContain("Branches to process: lab/feature-x");
    expect(prompt).toContain("Ask me before you delete one there.");
  });

  it("a merge into a branch on a remote is not pushed", async () => {
    expect(await promptAfter(merge(1), REMOTE)).toContain("leave the push to me");
  });

  it("Merge all doesn't expect a branch called main, and keeps worktrees with unsaved work", async () => {
    const prompt = await promptAfter(mergeAll, { worktrees: MOCK_WORKTREES_MULTI });
    expect(prompt).toContain("(main or master)");
    expect(prompt).toContain("Don't use --force.");
  });
});

// =============================================================================
// Project loading
// =============================================================================
describe("Project loading", () => {
  it("shows no-projects message when empty", async () => {
    fetchProjects.mockResolvedValue([]);
    renderGitPage();

    await waitFor(() => {
      expect(
        screen.getByText("No projects yet. Add one to see its git history.")
      ).toBeInTheDocument();
    });
  });

  it("doesn't say that there are none when they couldn't be loaded, and shows them after Retry", async () => {
    setupMocks();
    fetchProjects.mockRejectedValueOnce(new Error("Database is locked"));
    renderGitPage();
    expect(await screen.findByText("Couldn't load the projects: Database is locked")).toBeInTheDocument();
    expect(screen.queryByText(/No projects yet/)).toBeNull();
    fireEvent.click(screen.getByText("Retry"));
    expect(await screen.findByText("feature-x")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("doesn't call a section empty that couldn't be loaded, and keeps it once it is there", async () => {
    setupMocks();
    fetchGitBranches.mockRejectedValueOnce(new Error("Database is locked"));
    renderGitPage();
    expect(await screen.findByText("Couldn't load the git data: Database is locked")).toBeInTheDocument();
    expect(screen.getByText("Couldn't load the branches.")).toBeInTheDocument();
    expect(screen.queryByText("No branches.")).toBeNull();
    expect(screen.getByText("Initial commit")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Retry"));
    expect(await screen.findByText("feature-x")).toBeInTheDocument();

    for (const fetchIt of [fetchGitLog, fetchGitBranches, fetchGitStatus, fetchGitWorktrees]) fetchIt.mockRejectedValue(new Error("Database is locked"));
    fireEvent.click(screen.getByTitle("Refresh"));
    await waitFor(() => expect(fetchGitBranches).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(screen.getByTitle("Refresh")).toBeEnabled());
    expect(screen.getByText("feature-x")).toBeInTheDocument();
    expect(screen.getByText("Initial commit")).toBeInTheDocument();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });

  it("says in one line that a project doesn't use git", async () => {
    setupMocks({ worktrees: [], branches: [] });
    fetchGitLog.mockResolvedValue([]);
    fetchGitStatus.mockResolvedValue({ ...MOCK_STATUS_CLEAN, repo: false, branch: "" });
    renderGitPage();
    expect(await screen.findByText("This project doesn't use git.")).toBeInTheDocument();
    for (const text of [/Nothing to commit/, /No branches/, /No commits/, /No worktrees/]) expect(screen.queryByText(text)).toBeNull();
  });

  it("names no branch when none is checked out", async () => {
    setupMocks();
    fetchGitStatus.mockResolvedValue({ ...MOCK_STATUS_CLEAN, repo: true, branch: "" });
    renderGitPage();
    const line = (await screen.findByText("Nothing to commit")).parentElement;
    expect(line).toHaveTextContent(/^Nothing to commit$/);
    expect(screen.queryByText("This project doesn't use git.")).toBeNull();
  });

  it("selects first project by default and fetches git data", async () => {
    setupMocks();
    renderGitPage();

    await waitFor(() => {
      expect(fetchGitLog).toHaveBeenCalledWith("my-project");
      expect(fetchGitBranches).toHaveBeenCalledWith("my-project");
      expect(fetchGitStatus).toHaveBeenCalledWith("my-project");
      expect(fetchGitWorktrees).toHaveBeenCalledWith("my-project");
    });
  });
});
