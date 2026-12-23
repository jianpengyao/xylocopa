"""Worker Manager — host subprocess lifecycle for CC workers and agents."""

import asyncio
import logging
import os
import shutil
import subprocess
import time

from config import CLAUDE_BIN, PROJECTS_DIR
from models import Project

logger = logging.getLogger("orchestrator.worker")


class WorkerManager:
    """Manages CC worker subprocesses (ephemeral tasks and persistent agents)."""

    def __init__(self):
        self._verify_claude()
        self._ping_lock = asyncio.Lock()
        self._ping_answer = False
        self._ping_again_at = float("-inf")

    def _verify_claude(self):
        """Check that the claude CLI is available."""
        try:
            result = subprocess.run(
                [CLAUDE_BIN, "--version"],
                capture_output=True, text=True, timeout=10,
                env=self._clean_env(),
            )
            if result.returncode == 0:
                version = result.stdout.strip()
                logger.info("Claude CLI found: %s", version)
            else:
                logger.warning("Claude CLI returned non-zero: %s", result.stderr.strip())
        except FileNotFoundError:
            logger.warning(
                "Claude CLI '%s' not found — install it or set CLAUDE_BIN",
                CLAUDE_BIN,
            )
        except (subprocess.SubprocessError, OSError) as e:
            logger.warning("Failed to verify claude CLI: %s", e)

    @staticmethod
    def _clean_env() -> dict[str, str]:
        """Return os.environ without CLAUDECODE vars so spawned claude
        processes don't think they're nested inside another session.
        Sets XYLOCOPA_MANAGED=1 (and legacy AGENTHIVE_MANAGED=1) for general
        orchestrator context.
        Note: process distinction uses -p flag check, not this env var."""
        env = os.environ.copy()
        env.pop("CLAUDECODE", None)
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        env["XYLOCOPA_MANAGED"] = "1"
        env["AGENTHIVE_MANAGED"] = "1"  # legacy alias
        return env

    @staticmethod
    def _default_project_path(project_name: str) -> str:
        """Return the default path for a new project directory (clone/init only)."""
        if PROJECTS_DIR:
            return os.path.join(PROJECTS_DIR, project_name)
        return os.path.join("/projects", project_name)

    # =====================================================================
    # Project setup
    # =====================================================================

    def ensure_project_ready(self, project: Project) -> str:
        """Validate project directory exists. Returns the project path."""
        project_path = project.path
        if not os.path.isdir(project_path):
            raise FileNotFoundError(f"Project directory not found: {project_path}")
        logger.debug("Project %s ready at %s", project.name, project_path)
        return project_path

    def clone_project(self, project_name: str, git_url: str):
        """Clone a git repo into the projects directory."""
        project_path = self._default_project_path(project_name)
        if os.path.isdir(project_path):
            logger.info("Project dir %s already exists, skipping clone", project_path)
            return
        # Under another name until it is complete, so that nobody takes half a clone for the project.
        unfinished = os.path.join(os.path.dirname(project_path), f".{project_name}.cloning")
        shutil.rmtree(unfinished, ignore_errors=True)
        try:
            subprocess.run(
                ["git", "clone", "--", git_url, unfinished],
                check=True, capture_output=True, text=True, timeout=120,
            )
            os.rename(unfinished, project_path)
        except (subprocess.SubprocessError, OSError) as e:
            logger.error("Git clone failed for %s: %s", project_name, getattr(e, "stderr", None) or e)
            shutil.rmtree(unfinished, ignore_errors=True)
            raise
        logger.info("Cloned project %s from %s", project_name, git_url)

    def ensure_project_dir(self, project_name: str):
        """Ensure the project directory exists (for new projects only)."""
        project_path = self._default_project_path(project_name)
        os.makedirs(project_path, exist_ok=True)

    async def claude_answers(self) -> bool:
        """ping() without stopping the server, and not more often than needed:
        a good answer holds for a minute, a bad one for five seconds."""
        async with self._ping_lock:
            if time.monotonic() >= self._ping_again_at:
                self._ping_answer = await asyncio.to_thread(self.ping)
                self._ping_again_at = time.monotonic() + (60 if self._ping_answer else 5)
            return self._ping_answer

    def ping(self) -> bool:
        """Check if claude CLI is reachable. Can take 10 seconds."""
        try:
            result = subprocess.run(
                [CLAUDE_BIN, "--version"],
                capture_output=True, text=True, timeout=10,
                env=self._clean_env(),
            )
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
            logger.debug("Claude CLI ping failed: %s", e)
            return False
