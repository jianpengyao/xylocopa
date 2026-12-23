"""Git Manager — git operations via host subprocess."""

import logging
import os
import subprocess

logger = logging.getLogger("orchestrator.git")

# Identity written into each managed repo's local git config (and used for
# orchestrator-made commits such as merges). Both halves are overridable via
# env so a deployment can commit as e.g. its bot account.
DEFAULT_GIT_USER_NAME = "Xylocopa"
DEFAULT_GIT_USER_EMAIL = "xylocopa@localhost"

# Pre-rebrand identity that older orchestrators baked into project repos'
# .git/config. Only these exact values are ever rewritten — a user-set
# identity is never touched.
LEGACY_GIT_USER_NAMES = frozenset({"AgentHive"})
LEGACY_GIT_USER_EMAILS = frozenset({"agenthive@localhost"})


def git_identity() -> tuple[str, str]:
    """(user.name, user.email) the orchestrator commits as."""
    return (
        os.getenv("GIT_USER_NAME", DEFAULT_GIT_USER_NAME),
        os.getenv("GIT_USER_EMAIL", DEFAULT_GIT_USER_EMAIL),
    )


class GitManager:
    """Git operations executed as host subprocesses."""

    def _run_git(self, project_path: str, git_args: list[str], timeout: int = 30) -> str:
        """Run a git command against a project directory.

        Args:
            project_path: absolute path to the project directory.
            git_args: list of git arguments (e.g. ["log", "-n", "5"]).
        """
        cwd = project_path
        try:
            result = subprocess.run(
                ["git"] + git_args,
                cwd=cwd,
                capture_output=True, text=True, timeout=timeout,
            )
            if result.returncode != 0:
                # Conflicts of a merge are on stdout. Nothing at all means "no": no
                # such setting, for example.
                said = "\n".join(filter(None, [result.stderr.strip(), result.stdout.strip()]))
                if said:
                    logger.warning("Git command failed for %s: %s", cwd, said)
                    return f"ERROR: {said}"
            return result.stdout.rstrip()
        except FileNotFoundError:
            msg = f"Project directory not found: {cwd}"
            logger.warning(msg)
            return f"ERROR: {msg}"
        except subprocess.TimeoutExpired:
            logger.warning("Git command timed out for %s", cwd)
            return "ERROR: command timed out"

    def get_log(self, project_path: str, limit: int = 30) -> list[dict]:
        """Get recent commits for a project."""
        sep = "|||"
        fmt = f"%H{sep}%an{sep}%ae{sep}%aI{sep}%s"
        raw = self._run_git(project_path, ["log", f"--format={fmt}", "-n", str(limit)])
        if raw.startswith("ERROR:"):
            return []

        commits = []
        for line in raw.splitlines():
            parts = line.split(sep)
            if len(parts) >= 5:
                commits.append({
                    "hash": parts[0],
                    "author": parts[1],
                    "email": parts[2],
                    "date": parts[3],
                    "message": parts[4],
                })
        return commits

    def get_branches(self, project_path: str) -> list[dict]:
        """Get branches for a project."""
        raw = self._run_git(
            project_path,
            ["branch", "-a", "--format=%(refname:short)|||%(objectname:short)|||%(HEAD)"],
        )
        if raw.startswith("ERROR:"):
            return []

        branches = []
        for line in raw.splitlines():
            parts = line.split("|||")
            if len(parts) >= 3:
                branches.append({
                    "name": parts[0].strip(),
                    "commit": parts[1].strip(),
                    "current": parts[2].strip() == "*",
                })
            elif len(parts) >= 1:
                branches.append({"name": parts[0].strip(), "commit": "", "current": False})
        return branches

    def get_status(self, project_path: str) -> dict:
        """Get git status for a project: branch, staged, unstaged, untracked."""
        branch = self._run_git(project_path, ["branch", "--show-current"])
        if branch.startswith("ERROR:"):
            branch = "unknown"

        raw = self._run_git(project_path, ["status", "--porcelain"])
        if raw.startswith("ERROR:"):
            return {"branch": branch, "clean": True, "staged": [], "unstaged": [], "untracked": []}

        staged = []
        unstaged = []
        untracked = []
        for line in raw.splitlines():
            if len(line) < 3:
                continue
            x, y = line[0], line[1]
            path = line[3:]
            if x == "?":
                untracked.append(path)
            else:
                if x not in (" ", "?"):
                    staged.append({"status": x, "path": path})
                if y not in (" ", "?"):
                    unstaged.append({"status": y, "path": path})

        clean = len(staged) == 0 and len(unstaged) == 0 and len(untracked) == 0

        # Ahead of upstream (None if no upstream configured)
        ahead = None
        ahead_raw = self._run_git(project_path, ["rev-list", "--count", "@{upstream}..HEAD"])
        if not ahead_raw.startswith("ERROR:"):
            try:
                ahead = int(ahead_raw.strip())
            except ValueError:
                pass

        return {
            "branch": branch,
            "clean": clean,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
            "ahead": ahead,
        }

    def push(self, project_path: str, branch: str | None = None) -> dict:
        """Push current branch to origin."""
        args = ["push", "origin"]
        if branch:
            args.append(branch)
        result = self._run_git(project_path, args, timeout=60)
        if result.startswith("ERROR:"):
            return {"success": False, "error": result}
        return {"success": True, "message": result or "Push successful"}

    def get_worktrees(self, project_path: str) -> list[dict]:
        """List git worktrees for a project."""
        raw = self._run_git(project_path, ["worktree", "list", "--porcelain"])
        if raw.startswith("ERROR:"):
            return []

        worktrees = []
        current: dict = {}
        for line in raw.splitlines():
            if line.startswith("worktree "):
                if current:
                    worktrees.append(current)
                current = {"path": line[len("worktree "):]}
            elif line.startswith("HEAD "):
                current["commit"] = line[len("HEAD "):][:7]
            elif line.startswith("branch "):
                ref = line[len("branch "):]
                current["branch"] = ref.replace("refs/heads/", "")
            elif line == "bare":
                current["bare"] = True
            elif line == "detached":
                current["detached"] = True
        if current:
            worktrees.append(current)
        return worktrees

    def get_head(self, project_path: str) -> str | None:
        """Get current HEAD commit hash."""
        result = self._run_git(project_path, ["rev-parse", "HEAD"])
        if result.startswith("ERROR:"):
            return None
        return result.strip()

    def get_current_branch(self, project_path: str) -> str | None:
        """Get the current branch name."""
        result = self._run_git(project_path, ["branch", "--show-current"])
        if result.startswith("ERROR:"):
            return None
        return result.strip() or None

    def checkout(self, project_path: str, ref: str) -> str:
        """Checkout a branch or commit."""
        return self._run_git(project_path, ["checkout", ref])

    def reset_hard(self, project_path: str, commit: str) -> str:
        """Reset current branch to a specific commit.

        Stashes uncommitted PROGRESS.md changes before reset to prevent
        auto-summary data loss.
        """
        # Guard: stash uncommitted PROGRESS.md before destructive reset
        status = self._run_git(project_path, ["status", "--porcelain", "--", "PROGRESS.md"])
        if status.strip() and not status.startswith("ERROR:"):
            logger.warning("reset_hard: stashing uncommitted PROGRESS.md in %s", project_path)
            self._run_git(project_path, ["stash", "push", "-m", "auto-stash PROGRESS.md before reset", "--", "PROGRESS.md"])
        return self._run_git(project_path, ["reset", "--hard", commit])

    def get_diff(self, project_path: str, ref: str = "HEAD") -> str:
        """Get diff for a ref."""
        return self._run_git(project_path, ["diff", ref])

    def set_identity(self, project_path: str) -> None:
        """Write the orchestrator commit identity into the repo's local config."""
        name, email = git_identity()
        self._run_git(project_path, ["config", "user.name", name])
        self._run_git(project_path, ["config", "user.email", email])

    def migrate_legacy_identity(self, project_path: str) -> bool:
        """Rewrite a pre-rebrand ``AgentHive`` local identity to the current one.

        Older orchestrators wrote ``user.name=AgentHive`` /
        ``user.email=agenthive@localhost`` into each project's ``.git/config``
        during merges; the rebrand changed the code but not configs already on
        disk, so agents (and their worktrees, which share the parent's config)
        kept committing as AgentHive. Only the exact legacy values are
        rewritten — anything else is left alone. Returns True if changed.
        """
        # Quiet probe first — _run_git logs a warning on failure, and this
        # runs for every project at startup (some aren't repos, e.g. .xylo-internal).
        try:
            probe = subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=project_path, capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        if probe.returncode != 0 or probe.stdout.strip() != "true":
            return False
        cur_name = self._run_git(project_path, ["config", "--local", "--get", "user.name"])
        cur_email = self._run_git(project_path, ["config", "--local", "--get", "user.email"])
        if cur_name.startswith("ERROR:") or cur_email.startswith("ERROR:"):
            return False  # unreadable config
        new_name, new_email = git_identity()
        changed = False
        if cur_name in LEGACY_GIT_USER_NAMES:
            self._run_git(project_path, ["config", "user.name", new_name])
            changed = True
        if cur_email in LEGACY_GIT_USER_EMAILS:
            self._run_git(project_path, ["config", "user.email", new_email])
            changed = True
        if changed:
            logger.info("Migrated legacy git identity in %s: %s <%s> -> %s <%s>",
                        project_path, cur_name, cur_email,
                        new_name if cur_name in LEGACY_GIT_USER_NAMES else cur_name,
                        new_email if cur_email in LEGACY_GIT_USER_EMAILS else cur_email)
        return changed

    def merge_branch(self, project_path: str, branch: str, *,
                     no_ff: bool = False, message: str | None = None) -> dict:
        """Merge a branch into the current branch. Returns result dict."""
        current = self._run_git(project_path, ["branch", "--show-current"])
        if current.startswith("ERROR:"):
            return {"success": False, "error": current, "current_branch": "unknown"}

        # Somebody is resolving its conflicts, and the abort below would undo that.
        merging = self._run_git(project_path, ["rev-parse", "-q", "--verify", "MERGE_HEAD"])
        if merging:
            return {"success": False, "error": "Another merge is not finished in this project",
                    "current_branch": current}

        self.set_identity(project_path)

        merge_args = ["merge", branch]
        if no_ff:
            merge_args.append("--no-ff")
        if message:
            merge_args += ["-m", message]
        else:
            merge_args.append("--no-edit")
        result = self._run_git(project_path, merge_args)

        if result.startswith("ERROR:"):
            if "CONFLICT" in result:
                self._run_git(project_path, ["merge", "--abort"])
                return {
                    "success": False,
                    "error": "Merge conflict — manual resolution required",
                    "detail": result,
                    "current_branch": current,
                    "merged_branch": branch,
                }
            return {"success": False, "error": result, "current_branch": current}

        return {
            "success": True,
            "message": result,
            "current_branch": current,
            "merged_branch": branch,
        }

    def get_main_branch(self, project_path: str) -> str:
        """Detect the main branch name (main, master, etc.)."""
        ref = self._run_git(project_path, ["symbolic-ref", "refs/remotes/origin/HEAD"])
        if not ref.startswith("ERROR:"):
            return ref.replace("refs/remotes/origin/", "").strip()
        # Fallback: check if main or master exists
        for name in ("main", "master"):
            result = self._run_git(project_path, ["rev-parse", "--verify", name])
            if not result.startswith("ERROR:"):
                return name
        return "main"  # last resort default

    def remove_worktree(self, project_path: str, worktree_path: str) -> str:
        """Remove a git worktree. Git refuses if it has uncommitted work."""
        return self._run_git(project_path, ["worktree", "remove", worktree_path])

    def delete_branch(self, project_path: str, branch: str, *, force: bool = False) -> str:
        """Delete a local branch (-d, or -D if force=True)."""
        flag = "-D" if force else "-d"
        return self._run_git(project_path, ["branch", flag, branch])
