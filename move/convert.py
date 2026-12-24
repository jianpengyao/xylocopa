"""What a move changes in files, as functions from text to text. Nothing here
reads or writes a file, and no value of a setting is ever shown.

The names come from brand.json: the last former name becomes the present one.
"""

import json
import os
import re
import sys

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "orchestrator"))

import brand  # noqa: E402

NOW, OLD = brand.NOW, brand.PREVIOUS[0]

# Settings that the app reads. Any other name with the old beginning stops the move.
SETTINGS = {
    "ALLOWED_HOSTS", "BACKEND_URL", "DATA_DIR", "DIR", "HOOK_NONCE_MODE", "PERMISSION_TIMEOUT", "PORT", "PUBLIC_URL",
    "REMOTE_MCP_ALLOW_CIDRS", "REMOTE_MCP_NO_SECRETS", "REMOTE_MCP_PORT", "REMOTE_MCP_PUBLIC_HOST",
    "REMOTE_MCP_STATE_DIR", "REMOTE_MCP_TIER", "RSS_LEAK_PROBE_URL", "SAFETY_ALLOW_DIRS", "SAFETY_ASK_DIRS",
    "TELEMETRY", "TELEMETRY_ENDPOINT", "UPDATES", "WS_AUTH_RECHECK_S",
}
FOLDERS = ("data", "backups", "certs", "logs")  # they move, and a link stays behind
START_FILE = "ecosystem.config.cjs"  # without it nobody starts the old app by mistake

_OLD_NAME = re.compile(rf"\b(?:{'|'.join(OLD.env)})_([A-Z][A-Z0-9_]*)\b")
_SETTING = re.compile(r"(\s*(?:export\s+)?)([A-Za-z_]\w*)(\s*=)(.*)", re.DOTALL)
_SERVER = os.path.join("orchestrator", "mcp_server.py")
_SCRIPTS = {"session-start.sh": f"{NOW.slug}-session-start.sh"}  # under another name now
_NONCE_HEADERS = {"X-Xy-Hook-Nonce": "X-Hook-Nonce"}


# --- .env ---

def env(text: str, ports: dict, projects: str | None = None) -> tuple[str, list[str]]:
    """The .env with the new names, and the names it has that nobody knows.

    `ports` are those of the old installation (page, backend, remote), `projects` its
    projects folder: they are added where the file leaves them to the defaults, which
    are others now. Everything else stays as it is, to the byte.
    """
    wanted = {"PORT": ports["backend"], "FRONTEND_PORT": ports["page"],
              f"{NOW.env[-1]}_REMOTE_MCP_PORT": ports["remote"]}
    if projects:
        wanted["HOST_PROJECTS_DIR"] = projects
    unknown, lines = [], []

    def known(match):
        return f"{NOW.env[-1]}_{match[1]}" if match[1] in SETTINGS else match[0]

    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("#"):
            line = _OLD_NAME.sub(known, line)
        elif match := _SETTING.fullmatch(line):
            before, name, equals, value = match.groups()
            if (old := _OLD_NAME.fullmatch(name)) and old[1] not in SETTINGS:
                unknown.append(name)
            name = _OLD_NAME.sub(known, name)
            if name in wanted:
                default = wanted.pop(name)
                if value.strip() in ("", '""', "''"):
                    value = str(default) + value[len(value.rstrip("\r\n")):]
            line = before + name + equals + value
        lines.append(line)

    text = "".join(lines)
    if wanted:
        end = "\r\n" if "\r\n" in text else "\n"
        if text and not text.endswith(("\n", "\r")):
            text += end
        text += end.join([*([""] if text else []), f"# As it was in {OLD.name}",
                          *(f"{name}={value}" for name, value in wanted.items()), ""])
    return text, list(dict.fromkeys(unknown))


# --- JSON files ---

def _load(text: str) -> dict | None:
    try:
        data = json.loads(text.lstrip("\ufeff"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _dump(data, text: str) -> str:
    """As the file was written: its indent, and its last line break."""
    indent = re.search(r"[\[{]\r?\n([ \t]+)", text)
    return json.dumps(data, indent=indent[1] if indent else None, ensure_ascii=False) + ("\n" if text.endswith("\n") else "")


def _root(path) -> str:
    return os.path.normpath(os.fspath(path))


def mcp(text: str, ctx) -> str | None:
    """A project's .mcp.json with our server under the new name, or None if nothing
    changes. Only entries under a former name that start the old installation's server."""
    data = _load(text)
    servers = data.get("mcpServers") if data else None
    if not isinstance(servers, dict):
        return None
    old, new = os.path.join(_root(ctx.old), _SERVER), os.path.join(_root(ctx.new), _SERVER)

    def is_ours(name, server):
        args = server.get("args") if isinstance(server, dict) else None
        return name in [b.slug for b in brand.PREVIOUS] and isinstance(args, list) and old in args

    ours = [name for name, server in servers.items() if is_ours(name, server)]
    if not ours:
        return None
    entry = servers[ours[-1]]
    entry = {**entry, "args": [new if arg == old else arg for arg in entry["args"]]}
    result = {}
    for name, server in servers.items():
        if name in ours:
            result[NOW.slug] = entry
        elif name != NOW.slug:
            result[name] = server
    data["mcpServers"] = result
    return _dump(data, text)


def _names(text: str) -> str:
    """Names of variables and headers that hooks send."""
    for old, new in _NONCE_HEADERS.items():
        text = text.replace(old, new)
    for b in brand.PREVIOUS:
        for beginning in b.env:
            text = re.sub(rf"\b{beginning}_(AGENT_ID|HOOK_NONCE)\b", rf"{NOW.env[-1]}_\1", text)
    return text


def _hook(hook, ctx):
    if not isinstance(hook, dict):
        return hook
    if hook.get("type") == "http" and re.match(r"http://(localhost|127\.0\.0\.1):\d+/api/hooks/", str(hook.get("url"))):
        hook = dict(hook)
        if isinstance(hook.get("headers"), dict):
            hook["headers"] = {_names(name): _names(str(value)) for name, value in hook["headers"].items()}
        if isinstance(hook.get("allowedEnvVars"), list):
            hook["allowedEnvVars"] = list(dict.fromkeys(_names(str(name)) for name in hook["allowedEnvVars"]))
    elif isinstance(hook.get("command"), str):
        script = rf"(?<![\w/.-]){re.escape(_root(ctx.old))}(/orchestrator/(?:routers/\.\./)?hooks/)([\w.-]+)"
        command = re.sub(script, lambda m: _root(ctx.new) + m[1] + _SCRIPTS.get(m[2], m[2]), hook["command"])
        hook = {**hook, "command": command}
    return hook


def _tool(rule):
    """mcp__<old>__task_list in a permission rule."""
    return re.sub(rf"^mcp__{OLD.slug}(?=__|$)", f"mcp__{NOW.slug}", rule) if isinstance(rule, str) else rule


def settings(text: str, ctx) -> str | None:
    """A settings.json or settings.local.json of Claude Code with our hooks and the
    rules for our tools under the new name, or None if nothing changes."""
    data = _load(text)
    if data is None:
        return None
    before = json.dumps(data)

    hooks = data.get("hooks")
    for event, groups in hooks.items() if isinstance(hooks, dict) else ():
        if not isinstance(groups, list):
            continue
        result = []
        for group in groups:
            changed = group
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                changed = {**group, "hooks": [_hook(hook, ctx) for hook in group["hooks"]]}
            # The new installation may have put its own there already.
            if changed == group or changed not in [*groups, *result]:
                result.append(changed)
        hooks[event] = result

    permissions = data.get("permissions")
    for kind in ("allow", "ask", "deny"):
        if isinstance(permissions, dict) and isinstance(permissions.get(kind), list):
            permissions[kind] = [_tool(rule) for rule in permissions[kind]]
    for kind in ("enabledMcpjsonServers", "disabledMcpjsonServers"):
        if isinstance(data.get(kind), list):
            data[kind] = [NOW.slug if name == OLD.slug else name for name in data[kind]]

    return None if json.dumps(data) == before else _dump(data, text)


def pm2(text: str, ctx) -> str | None:
    """pm2's list for the next boot without the processes of the old installation, or
    None if it has none."""
    try:
        entries = json.loads(text)
    except ValueError:
        return None
    if not isinstance(entries, list):
        return None
    others = [entry for entry in entries if not is_pm2_entry(entry, ctx.old)]
    return None if others == entries else _dump(others, text)


def is_pm2_entry(entry, root) -> bool:
    """A process that pm2 runs in the folder `root`."""
    if not isinstance(entry, dict):
        return False
    cwd = _root(entry.get("pm_cwd") or entry.get("cwd") or "/")
    return cwd == _root(root) or cwd.startswith(_root(root) + "/")


# --- Other texts ---

def template(text: str) -> str:
    """A template of the internal project. The projects folder keeps its name."""
    text = _names(text)
    text = re.sub(rf"\b{OLD.name}\b", NOW.name, text)
    text = text.replace(OLD.internal_project, NOW.internal_project)
    text = re.sub(rf"(?<![A-Za-z0-9]){OLD.slug}(?![A-Za-z0-9]|-projects)", NOW.slug, text)
    # Two names of one variable became one.
    return re.sub(rf'"({NOW.env[-1]}_\w+)"(?:,\s*"\1")+', r'"\1"', text)


def exclude(text: str) -> str:
    """.git/info/exclude of the old repository: .gitignore has "data/", which does not
    cover a link, and git clean would remove the links."""
    lines = [f"/{name}" for name in (*FOLDERS, f"{START_FILE}.moved") if f"/{name}" not in text.splitlines()]
    if not lines:
        return text
    return text + ("" if not text or text.endswith("\n") else "\n") + "".join(f"{line}\n" for line in lines)
