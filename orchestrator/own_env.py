"""The settings of one installation, kept apart from those of another one.

All agents on a computer share one tmux server. Its environment can hold the
settings of the installation that started it, and every pane gets them: agents,
MCP servers, hooks, shells, scripts. Therefore
- what we start gets no such setting, neither another installation's nor ours
  (route_helpers.py; ecosystem.config.cjs for pm2). Ours are in .env;
- what may have been started from a pane of another installation drops its
  settings before it reads any (config.py, mcp_server.py).

Only the standard library: the MCP server runs on any python3.
"""

import os

import brand

# Folders, files and addresses. ecosystem.config.cjs has the same list.
PLACES = frozenset({
    "PORT", "FRONTEND_PORT", "BACKEND_HOST", "CORS_ORIGINS",
    "DB_PATH", "LOG_DIR", "BACKUP_DIR", "PROJECTS_DIR", "HOST_PROJECTS_DIR",
    "PROJECT_CONFIGS_PATH", "DISPLAY_DIR", "UPLOADS_DIR", "DROPBOX_SYNC_DIR",
})
# pm2 talks to the backend over a file that its children don't have: node ends at
# once when it finds the number of it. The other one is for the backend's memory.
FROM_PM2 = frozenset({"NODE_CHANNEL_FD", "NODE_CHANNEL_SERIALIZATION_MODE", "MALLOC_ARENA_MAX"})
_PREFIXES = tuple(f"{prefix}_" for b in brand.ALL for prefix in b.env)
_OF_AN_AGENT = tuple({b.var(name)[len(b.env[-1]):] for b in brand.ALL for name in ("AGENT_ID", "HOOK_NONCE")})


def is_setting(name: str) -> bool:
    return name in PLACES or name.startswith(_PREFIXES)


def _of_another_installation(environ) -> bool:
    """ecosystem.config.cjs always sets these two, in the folder of its installation."""
    for name, place in (("DB_PATH", "data/orchestrator.db"), ("PROJECT_CONFIGS_PATH", "project-configs")):
        path = environ.get(name) or ""
        if os.path.isabs(path) and path.endswith(f"/{place}"):
            if os.path.realpath(path[:-len(place)]) != os.path.realpath(brand.ROOT):
                return True
    return False


def drop_foreign(environ=os.environ) -> None:
    """Remove the settings of another installation, but not which agent this is."""
    if _of_another_installation(environ):
        for name in [n for n in environ if is_setting(n) and not n.endswith(_OF_AN_AGENT)]:
            del environ[name]
