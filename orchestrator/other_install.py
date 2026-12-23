"""An app with the last former name (brand.PREVIOUS[0]) on this computer, beside this one.

Its projects and ports are not ours, until `./tidier move run` has taken its data
over (brand.OWN). Everything here only reads. What isn't there or can't be read
means that nothing was found, and is no error.
"""

import glob
import json
import logging
import os
from dataclasses import dataclass

import psutil

import brand
from config import PORT
from env_file import read_key
from registry import read_registry

logger = logging.getLogger("orchestrator")


@dataclass
class Install:
    name: str
    folders: set[str]  # with its projects
    projects: set[str]  # from its registry, they can be anywhere
    ports: set[int]

    def has(self, path: str) -> bool:
        path = os.path.realpath(path)
        return path in self.projects or any((path + "/").startswith(folder + "/") for folder in self.folders)


def _pm2_folders(slug: str) -> set[str]:
    """Working folders of its processes, from the list that pm2 saved and those that run."""
    home = os.path.expanduser(os.environ.get("PM2_HOME") or "~/.pm2")
    folders = set()
    try:
        with open(os.path.join(home, "dump.pm2"), encoding="utf-8") as f:
            folders = {str(p.get("pm_cwd")) for p in json.load(f) if str(p.get("name")).startswith(f"{slug}-")}
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    for path in glob.glob(os.path.join(glob.escape(home), "pids", f"{slug}-*.pid")):
        try:
            with open(path) as f:
                folders.add(psutil.Process(int(f.read())).cwd())
        except (OSError, ValueError, psutil.Error):
            pass
    return folders


def _roots(slug: str) -> list[str]:
    """Folders that hold the program: the usual ones, and those that pm2 knows."""
    pm2 = _pm2_folders(slug)
    candidates = [os.path.expanduser(f"~/{slug}"), os.path.expanduser(f"~/{slug}-main"),
                  *pm2, *(os.path.dirname(folder) for folder in pm2)]
    roots = {os.path.realpath(root) for root in candidates
             if os.path.isfile(os.path.join(root, "orchestrator", "main.py"))}
    return sorted(roots - {os.path.realpath(brand.ROOT)})


def _settings(root: str, names: tuple[str, ...]) -> list[str]:
    env = os.path.join(root, ".env")
    return [os.path.expanduser(value) for name in names if (value := read_key(env, name))]


def _projects(root: str) -> list[str]:
    """Folders of the projects in its registry."""
    configs = (_settings(root, ("PROJECT_CONFIGS_PATH",)) or ["project-configs"])[0]
    try:
        projects = read_registry(os.path.join(root, configs, "registry.yaml"))["projects"]
        return [p["path"] for p in projects if isinstance(p, dict) and isinstance(p.get("path"), str)]
    except Exception:  # noqa: BLE001: a file of somebody else, it can hold anything
        logger.warning("The list of projects in %s can't be read", root)
        return []


def find() -> Install | None:
    """The one that is installed here and still has its own data, or None."""
    old = brand.PREVIOUS[0]
    if old in brand.OWN:
        return None
    roots = _roots(old.slug)
    if not roots and not os.path.isdir(os.path.expanduser(f"~/{old.folder}")):
        return None
    folders, projects, ports = [os.path.expanduser(f"~/{old.projects_folder}")], [], set(old.ports.values())
    for root in roots:
        folders += _settings(root, ("HOST_PROJECTS_DIR", "PROJECTS_DIR"))
        projects += _projects(root)
        names = ("PORT", "FRONTEND_PORT", *(f"{env}_REMOTE_MCP_PORT" for env in old.env))
        ports |= {int(port) for port in _settings(root, names) if port.isdecimal()}
    return Install(old.name, *({os.path.realpath(p) for p in paths if os.path.isabs(p)} for paths in (folders, projects)),
                   ports)


def refusal(path: str) -> str | None:
    """Why the project in this folder can't be used here: one sentence, or None."""
    other = find()
    if other is None or not other.has(path):
        return None
    return (f"This project belongs to {other.name} on this computer. "
            f"To bring it over to {brand.NOW.name}, start with ./{brand.NOW.slug} move check.")


def protected_ports() -> set[int]:
    """Ports of the page, the backend and the remote MCP server, ours and those of the other one."""
    ours = {
        "page": os.environ.get("FRONTEND_PORT"),
        "backend": str(PORT),
        "remote": os.environ.get(f"{brand.NOW.env[0]}_REMOTE_MCP_PORT"),
    }
    other = find()
    return {int(port) if port and port.isdecimal() else brand.PORTS[part] for part, port in ours.items()} | (
        other.ports if other else set())
