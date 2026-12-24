"""What the app wrote as Xylocopa, and before that as AgentHive, goes on working in Tidier.

The old names stand here as they are, not taken from brand.py: these tests have to
fail when a name is missing there. So a rename must not change this file.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import auth_store
import brand
import env_file
import mcp_remote
import own_env
import project_programs
import project_scaffolder
import route_helpers
import session_cache
import telemetry
from models import Agent, AgentStatus, Project
from routers import agents, projects, terminal

AGENT = "aaaa11112222"


@pytest.fixture
def moved(monkeypatch, tmp_path):
    """The data of an installation of Xylocopa was moved here. Returns its folder."""
    root = tmp_path / "xylocopa"
    (root / "orchestrator").mkdir(parents=True)
    (root / "orchestrator" / "mcp_server.py").touch()
    monkeypatch.setattr(brand, "OWN", brand.ALL[:2])
    monkeypatch.setattr(brand, "OWN_ROOTS", [brand.ROOT, str(root)])
    return str(root)


# ---- Logins and tokens ----

@pytest.mark.parametrize("prefix", ["xys_", "tds_"])
def test_logins_stay_valid(db_session, monkeypatch, prefix):
    monkeypatch.setattr(auth_store, "SESSION_TOKEN_PREFIX", prefix)
    token, row = auth_store.create_session(db_session)
    monkeypatch.undo()
    assert token.startswith(prefix)
    result = auth_store.authenticate(db_session, token)
    assert result.ok and result.kind == "session"
    assert auth_store.lookup_session_id(db_session, token) == row.id
    # The next login on this device replaces it.
    new, new_row = auth_store.create_session(db_session)
    assert new.startswith("tds_")
    assert auth_store.retire_superseded(db_session, new_row, previous_token=token) == 1
    assert not auth_store.authenticate(db_session, token).ok


def test_the_duet_token_stays_valid(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_remote, "STATE_DIR", str(tmp_path))
    monkeypatch.setattr(mcp_remote, "TOKEN_PREFIX", "xyr_")
    old = mcp_remote.new_token()
    monkeypatch.setattr(mcp_remote, "TOKEN_PREFIX", "tdr_")
    assert old.startswith("xyr_") and mcp_remote.token_ok(old)


@pytest.mark.parametrize("prefix", ["xyr_", "tdr_"])
def test_no_duet_token_gets_published(tmp_path, monkeypatch, prefix):
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    token = prefix + hashlib.sha256(b"token").hexdigest()[:43]

    def git(*arguments, **options):
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@localhost", *arguments],
                              capture_output=True, text=True, **options)

    git("init", "-q", check=True)
    (tmp_path / "notes").write_text(f"token = {token}\n")
    git("add", "notes", check=True)
    git("commit", "-q", "-m", "x", check=True)
    commit = git("rev-parse", "HEAD", check=True).stdout.strip()
    hook = os.path.join(brand.ROOT, "tools", "git-hooks", "pre-push")
    done = subprocess.run([sys.executable, hook, "origin"], cwd=tmp_path, capture_output=True, text=True,
                          input=f"refs/heads/main {commit} refs/heads/main {'0' * 40}\n")
    assert done.returncode == 1 and "what looks like a Duet token" in done.stderr


# ---- Chats and files ----

@pytest.mark.anyio
@pytest.mark.parametrize("folder", [".xylocopa/uploads", ".agenthive/uploads", ".tidier/uploads"])
async def test_attachments(client, db_session, db_engine, tmp_path, monkeypatch, folder):
    import asset_index
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.commit()
    (tmp_path / folder).mkdir(parents=True)
    (tmp_path / folder / "ab12_pic.png").write_bytes(b"x" * 100)
    assert (await client.get("/api/uploads/ab12_pic.png")).content == b"x" * 100

    from sqlalchemy.orm import sessionmaker
    monkeypatch.setattr("routers.system.SessionLocal", sessionmaker(bind=db_engine))
    categories = {c["name"]: c for c in (await client.get("/api/system/storage")).json()["categories"]}
    assert categories["Uploads"]["size_bytes"] == 100

    # What the user sent isn't among the pictures that agents made.
    resolver = asset_index.Resolver({"app": str(tmp_path)})
    assert resolver.resolve("app", None, f"{folder}/ab12_pic.png") is None
    assert resolver.resolve("app", None, f"{tmp_path}/{folder}/ab12_pic.png") is None


@pytest.mark.parametrize("now", ["tidier-projects", "xylocopa-projects"])
@pytest.mark.parametrize("then", ["xylocopa-projects", "agenthive-projects"])
def test_paths_in_old_chats(tmp_path, now, then):
    """Also where the projects have stayed in the folder with the old name."""
    import asset_index
    (tmp_path / now / "app").mkdir(parents=True)
    (tmp_path / now / "app" / "plot.png").touch()
    resolver = asset_index.Resolver({"app": str(tmp_path / now / "app")})
    for folder in (then, now):
        path = str(tmp_path / folder / "app" / "plot.png")
        assert resolver.resolve("app", None, path, require_exists=True) == "plot.png"


@pytest.mark.parametrize("name", ["xylocopa", "agenthive"])
def test_prompts_in_old_chats(name):
    import jsonl_parser
    marker = f"<!-- {name}-prompt agent_id=abc msg_id=def -->"
    assert jsonl_parser.parse_prompt_marker(marker) == {"agent_id": "abc", "msg_id": "def"}
    assert jsonl_parser.is_wrapped_prompt(f"{marker}\nHello")
    prompt = ("You are working in project: app\nProject path: /srv/app\n\n"
              "First read the project's CLAUDE.md to understand project conventions.\n\nHello")
    assert jsonl_parser.strip_agent_preamble(f"{marker}\n{prompt}") == jsonl_parser.strip_agent_preamble(prompt) == "Hello"


# ---- Projects ----

@pytest.mark.parametrize("name, email", [("Xylocopa", "xylocopa@localhost"), ("AgentHive", "agenthive@localhost")])
def test_git_identity(tmp_path, monkeypatch, name, email):
    from git_manager import GitManager
    for variable in ("GIT_USER_NAME", "GIT_USER_EMAIL"):
        monkeypatch.delenv(variable, raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    config = tmp_path / ".git" / "config"
    config.write_text(config.read_text() + f"[user]\n\tname = {name}\n\temail = {email}\n")
    assert GitManager().migrate_legacy_identity(str(tmp_path))
    assert "name = Tidier\n" in config.read_text() and "email = tidier@localhost\n" in config.read_text()


def mcp_entry(root) -> dict:
    return {"command": "python3", "args": [f"{root}/orchestrator/mcp_server.py"]}


def mcp_entries(project, servers: dict) -> dict:
    """The MCP servers of a project after a launch there."""
    path = project / ".mcp.json"
    path.write_text(json.dumps({"mcpServers": servers}))
    agents._write_mcp_config(str(project))
    return json.loads(path.read_text())["mcpServers"]


@pytest.mark.parametrize("name", ["xylocopa", "agenthive"])
def test_the_mcp_entry_gets_the_new_name(tmp_path, moved, name):
    other = {"command": "npx", "args": ["tools"]}
    new = {"tidier": mcp_entry(brand.ROOT)}
    assert mcp_entries(tmp_path, {name: mcp_entry(moved), "other": other}) == {"other": other, **new}
    assert mcp_entries(tmp_path, {name: mcp_entry(brand.ROOT)}) == new
    assert mcp_entries(tmp_path, {name: mcp_entry("/gone/xylocopa")}) == new
    assert mcp_entries(tmp_path, {name: other}) == {name: other, **new}  # only the same name


def test_an_installation_that_runs_beside_this_one_keeps_its_mcp_entry(tmp_path):
    (tmp_path / "xylocopa" / "orchestrator").mkdir(parents=True)
    (tmp_path / "xylocopa" / "orchestrator" / "mcp_server.py").touch()
    theirs = mcp_entry(tmp_path / "xylocopa")
    assert mcp_entries(tmp_path, {"xylocopa": theirs}) == {"xylocopa": theirs, "tidier": mcp_entry(brand.ROOT)}


def test_the_old_repository_keeps_the_mcp_entry_that_it_was_published_with(moved):
    published = {"xylocopa": {"command": "python3", "args": ["orchestrator/mcp_server.py"]}}
    assert mcp_entries(Path(moved), published) == published


def test_what_xylocopa_wrote_needs_no_permission(tmp_path, moved):
    """After a move, the first launch in a project comes before the new entries are written."""
    hook = {"type": "command", "command": f"{moved}/orchestrator/routers/../hooks/pretooluse-safety.py"}
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.local.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [hook]}]}}))
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"xylocopa": mcp_entry(moved)}}))
    assert project_programs.find_programs(str(tmp_path)) == []


def test_before_a_move_it_needs_permission(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {"xylocopa": mcp_entry("/srv/xylocopa")}}))
    assert [p.title for p in project_programs.find_programs(str(tmp_path))] == ["MCP server xylocopa"]


@pytest.mark.parametrize("after_a_move", [False, True])
def test_the_session_hook_of_xylocopa(request, tmp_path, monkeypatch, after_a_move):
    if after_a_move:
        request.getfixturevalue("moved")
    monkeypatch.setattr("config.CLAUDE_HOME", str(tmp_path))
    theirs, others = ({"hooks": [{"type": "command", "command": f"{tmp_path}/{script}"}]} for script in (
        "xylocopa/orchestrator/routers/../hooks/session-start.sh", "copy/orchestrator/hooks/session-start.sh"))
    (tmp_path / "settings.json").write_text(json.dumps({"hooks": {"SessionStart": [theirs, others]}}))
    agents._write_global_session_hook()
    *left, own = json.loads((tmp_path / "settings.json").read_text())["hooks"]["SessionStart"]
    assert own["hooks"][0]["command"].endswith("/tidier-session-start.sh")
    assert left == ([others] if after_a_move else [theirs, others])


@pytest.mark.parametrize("folder", [".xylo-internal", ".agenthive-internal", ".tidier-internal"])
def test_templates_that_the_user_changed(tmp_path, monkeypatch, folder):
    """Hooks with the old variables would send an empty agent id, and nothing would arrive."""
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path))
    templates = tmp_path / folder / "templates"
    templates.mkdir(parents=True)
    hook = {"type": "http", "url": "{{BASE_URL}}/agent-stop", "headers": {"X-Agent-Id": "$XY_AGENT_ID"},
            "allowedEnvVars": ["XY_AGENT_ID", "AHIVE_AGENT_ID"]}
    old = json.dumps({"Stop": [{"hooks": [hook, {"type": "command", "command": "notify-send XY_ done"}]}]})
    (templates / "agent-hooks.json").write_text(old)
    (templates / "claude-md-universal.md").write_text("- Logs: `${XY_AGENT_ID}.log`, before `$AHIVE_AGENT_ID`\n")

    for _ in range(2):
        http, own = agents._agent_hooks()["Stop"][0]["hooks"]
        assert http["headers"]["X-Agent-Id"] == "$TIDIER_AGENT_ID"
        assert http["allowedEnvVars"] == ["TIDIER_AGENT_ID", "TIDIER_HOOK_NONCE", "TMUX_PANE"]
        assert own["command"] == "notify-send XY_ done"
        text = project_scaffolder.load_template("claude-md-universal.md", "default")
        assert text == "- Logs: `${TIDIER_AGENT_ID}.log`, before `$TIDIER_AGENT_ID`\n"
        assert (tmp_path / ".tidier-internal" / "templates" / "claude-md-universal.md").read_text() == text
    if folder != ".tidier-internal":
        assert (templates / "agent-hooks.json").read_text() == old  # an installation beside this one reads it


@pytest.mark.anyio
async def test_the_old_internal_project_stays_hidden(client, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path))
    monkeypatch.setattr(projects, "PROJECT_CONFIGS_PATH", str(tmp_path))
    for name in ("app", ".xylo-internal"):
        (tmp_path / name).mkdir()
        db_session.add(Project(name=name, display_name=name, path=str(tmp_path / name)))
    db_session.commit()
    projects.ensure_internal_project(db_session)
    assert db_session.get(Project, ".tidier-internal")
    assert [p["name"] for p in (await client.get("/api/projects")).json()] == ["app"]


def test_dropbox_rules(tmp_path):
    from dropbox_sync.ignore import DEFAULT_IGNORE_RULES, IgnoreRules
    assert {".xylo-internal/", ".tidier-internal/"} <= set(DEFAULT_IGNORE_RULES)

    def rules():
        return IgnoreRules.build(str(tmp_path), include_defaults=False)._rules_lines

    (tmp_path / ".xylocopa-syncignore").write_text("*.log\n")
    assert rules() == ["*.log"]
    (tmp_path / ".tidier-syncignore").write_text("*.tmp\n")
    assert rules() == ["*.tmp"]


@pytest.mark.parametrize("folder", [".xylocopa", ".agenthive"])
def test_whoever_turned_the_heartbeat_off_gets_none(tmp_path, monkeypatch, folder):
    monkeypatch.setattr(telemetry, "TELEMETRY_DIR", tmp_path / ".tidier")
    monkeypatch.setattr(telemetry, "CONFIG_FILE", tmp_path / ".tidier" / "config.yaml")
    monkeypatch.delenv("TIDIER_TELEMETRY", raising=False)
    assert telemetry.get_status()["enabled"]
    (tmp_path / folder).mkdir()
    for text in ("telemetry: false", "telemetry: ["):
        (tmp_path / folder / "config.yaml").write_text(text)
        assert not telemetry.get_status()["enabled"]
    assert telemetry.set_enabled(True)["enabled"]  # in Tidier
    assert (tmp_path / folder / "config.yaml").read_text() == "telemetry: ["


# ---- Agents, here and in an installation of Xylocopa ----

@pytest.mark.parametrize("name", ["XY_AGENT_ID", "AHIVE_AGENT_ID", "TIDIER_AGENT_ID"])
def test_what_agents_start_is_not_the_users(name):
    environ = f"HOME=/h\0{name}={AGENT}\0PATH=/bin\0".encode()
    assert route_helpers.agent_id_in_environ(environ) == AGENT
    assert route_helpers.agent_id_in_environ(environ.replace(name.encode(), b"NO_" + name.encode())) is None


def test_helpers_do_not_inherit_the_identity_of_an_agent(monkeypatch):
    names = ("XY_AGENT_ID", "XY_HOOK_NONCE", "AHIVE_AGENT_ID", "TIDIER_AGENT_ID", "TIDIER_HOOK_NONCE")
    for name in names:
        monkeypatch.setenv(name, "x")
    assert not set(names) & route_helpers.subprocess_clean_env().keys()


def pane(session):
    return {"%1": {"session_name": session, "pid": 1, "cwd": "/srv/app", "is_orchestrator": False}}


def test_sessions_of_an_installation_beside_this_one_are_not_ours(db_session):
    from agent_dispatcher import AgentDispatcher
    agent = Agent(id=AGENT, project="app", name="a", status=AgentStatus.IDLE, tmux_pane="%1")
    assert route_helpers.is_managed_tmux_session("xy-aaaa1111") and not route_helpers.is_managed_tmux_session("work")
    assert route_helpers.tmux_session_candidates(AGENT) == ["td-aaaa1111"]
    assert route_helpers.tmux_session_to_agent_prefix("xy-aaaa1111") is None
    # The number of its pane now belongs to an agent of Xylocopa.
    assert not AgentDispatcher._runs_in_its_pane(db_session, agent, pane("xy-bbbb1111"))
    assert AgentDispatcher._runs_in_its_pane(db_session, agent, pane("td-aaaa1111"))
    assert AgentDispatcher._runs_in_its_pane(db_session, agent, pane("work"))


def test_after_a_move_its_agents_are_ours(db_session, moved):
    from agent_dispatcher import AgentDispatcher
    agent = Agent(id=AGENT, project="app", name="a", status=AgentStatus.IDLE, tmux_pane="%1")
    assert route_helpers.tmux_session_candidates(AGENT) == ["td-aaaa1111", "xy-aaaa1111"]
    assert route_helpers.tmux_session_to_agent_prefix("xy-aaaa1111") == "aaaa1111"
    assert AgentDispatcher._runs_in_its_pane(db_session, agent, pane("xy-aaaa1111"))


@pytest.mark.parametrize("what", ["/clear", "claude -p", "nothing new", "long ago", "not written", "not moved"])
def test_sessions_that_xylocopa_noted_and_did_not_follow(request, db_session, tmp_path, monkeypatch, what):
    """It follows /clear only after some idle minutes. The note must not stay either:
    after a way back it would lead Xylocopa to an old session."""
    if what != "not moved":
        request.getfixturevalue("moved")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr("routers.agents.PENDING_UNLINKED_DIR", str(tmp_path / "td-pending-unlinked"))
    monkeypatch.setattr("session_cache.CLAUDE_HOME", str(tmp_path / "claude"))
    folder = Path(session_cache.session_source_dir(str(tmp_path / "app")))
    folder.mkdir(parents=True)
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.flush()
    db_session.add(Agent(id=AGENT, project="app", name="a", status=AgentStatus.IDLE, session_id="before"))
    db_session.commit()
    entry = {"type": "user", "entrypoint": "sdk-cli" if what == "claude -p" else "cli"}
    for session in ("before", "next"):
        if (what, session) != ("not written", "next"):
            # The last letter is not complete: Claude Code is writing.
            (folder / f"{session}.jsonl").write_bytes(json.dumps(entry, separators=(",", ":")).encode() + b"\n\xe2")
    note = tmp_path / f"xy-{AGENT}.newsession"
    note.write_text("before\n" if what == "nothing new" else "next\n")
    if what == "long ago":
        os.utime(note, (time.time() - 600,) * 2)

    agents._do_replay_pending_unlinked(db_session)
    assert route_helpers.announced_session(AGENT) == ("next" if what == "/clear" else "")
    assert note.exists() == (what == "not moved")


@pytest.mark.parametrize("after_a_move", [False, True])
def test_sessions_that_began_while_neither_app_ran(request, db_session, tmp_path, monkeypatch, after_a_move):
    if after_a_move:
        request.getfixturevalue("moved")
    monkeypatch.setattr("routers.agents.PENDING_UNLINKED_DIR", str(tmp_path / "td-pending-unlinked"))
    seen = []
    monkeypatch.setattr(agents, "_replay_session_start", lambda db, event, *a: seen.append(event["session_id"]) or "skipped")
    monkeypatch.setattr("agent_dispatcher._build_tmux_claude_map", dict)
    for name in ("td", "xy"):
        (tmp_path / f"{name}-pending-unlinked").mkdir()
        (tmp_path / f"{name}-pending-unlinked" / "pane-7.json").write_text(json.dumps({"session_id": name, "cwd": "/srv"}))
    agents._do_replay_pending_unlinked(db_session)
    assert seen == (["td", "xy"] if after_a_move else ["td"])
    assert (tmp_path / "xy-pending-unlinked" / "pane-7.json").exists() == (not after_a_move)


@pytest.mark.parametrize("after_a_move", [False, True])
def test_the_web_terminal_that_is_still_open(request, monkeypatch, after_a_move):
    if after_a_move:
        request.getfixturevalue("moved")
    running = {"=xylocopa-shell"}

    def tmux(command, **options):
        if command[1] == "new-session":
            running.add("=" + command[command.index("-s") + 1])
        return subprocess.CompletedProcess(command, 0 if command[1] == "new-session" or command[-1] in running else 1, "", "")

    monkeypatch.setattr("subprocess.run", tmux)
    for _ in range(2):
        assert terminal._ensure_shell_session() == ("xylocopa-shell" if after_a_move else "tidier-shell")


@pytest.mark.parametrize("after_a_move", [False, True])
def test_web_servers_that_its_agents_started(request, monkeypatch, after_a_move):
    import webapp_reaper
    if after_a_move:
        request.getfixturevalue("moved")
    server = MagicMock(pid=0, **{"environ.return_value": {"XY_AGENT_ID": AGENT}, "children.return_value": []})
    monkeypatch.setattr(webapp_reaper, "_listener_procs", lambda port: [server])
    monkeypatch.setattr("psutil.wait_procs", lambda procs, timeout: (procs, []))
    webapp_reaper._kill_port(5173, AGENT)
    assert server.terminate.called is after_a_move


@pytest.mark.parametrize("after_a_move", [False, True])
def test_the_variable_that_projects_name_in_their_claude_md(request, tmp_path, monkeypatch, after_a_move):
    if after_a_move:
        request.getfixturevalue("moved")
    monkeypatch.setenv("SHELL", "/bin/sh")
    out = tmp_path / "env"
    route_helpers.create_tmux_claude_session("t-old-names", str(tmp_path), f"env > {out}.part && mv {out}.part {out}", AGENT)
    try:
        deadline = time.time() + 15
        while not out.exists() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        subprocess.run(["tmux", "kill-session", "-t", "=t-old-names"], capture_output=True)
    lines = out.read_text().splitlines()
    assert f"TIDIER_AGENT_ID={AGENT}" in lines
    assert (f"XY_AGENT_ID={AGENT}" in lines) is after_a_move


@pytest.mark.parametrize("after_a_move", [False, True])
def test_what_says_that_the_data_was_moved(tmp_path, after_a_move):
    for name in ("orchestrator", "brand.json"):
        (tmp_path / name).symlink_to(Path(brand.ROOT) / name)
    (tmp_path / "data").mkdir()
    if after_a_move:
        (tmp_path / "data" / "moved-from.json").write_text('{"root": "/srv/xylocopa"}')
    done = subprocess.run([sys.executable, "-c", "import brand; print(*brand.OWN_ROOTS, *(b.slug for b in brand.OWN))"],
                          cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(tmp_path / "orchestrator")},
                          capture_output=True, text=True, check=True)
    assert done.stdout.split() == (
        [str(tmp_path), "/srv/xylocopa", "tidier", "xylocopa"] if after_a_move else [str(tmp_path), "tidier"])


# ---- Beside an installation of Xylocopa: no setting of it comes over ----

def its_settings(root):
    """What Xylocopa's backend leaves in the environment of the tmux server it starts."""
    return {"PORT": "8080", "FRONTEND_PORT": "3000", "BACKEND_HOST": "0.0.0.0", "HOST_PROJECTS_DIR": f"{root}-projects",
            "PROJECTS_DIR": f"{root}-projects", "DB_PATH": f"{root}/data/orchestrator.db", "LOG_DIR": f"{root}/logs",
            "BACKUP_DIR": f"{root}/backups", "PROJECT_CONFIGS_PATH": f"{root}/project-configs",
            "DISPLAY_DIR": f"{root}/data/display", "UPLOADS_DIR": f"{root}/uploads", "CORS_ORIGINS": "https://localhost:3000",
            "DROPBOX_SYNC_DIR": f"{root}/data/dropbox", "XYLOCOPA_REMOTE_MCP_STATE_DIR": f"{root}/data/remote_mcp",
            "XY_PORT": "8080", "XY_AGENT_ID": "bbbb11112222", "XY_HOOK_NONCE": "n"}


def clean_environ(**more):
    return {**{name: os.environ[name] for name in ("PATH", "HOME")}, **more}


@pytest.fixture
def its_tmux_server(tmp_path, monkeypatch):
    """A tmux server that Xylocopa started, with one of its agents. Returns what is in it."""
    settings = its_settings(tmp_path / "xylocopa")
    folder = tempfile.mkdtemp(prefix="td-tmux-", dir="/tmp")
    monkeypatch.setenv("TMUX_TMPDIR", folder)
    monkeypatch.setenv("SHELL", "/bin/sh")
    subprocess.run(["tmux", "new-session", "-d", "-s", "xy-bbbb1111", "sleep 100"], check=True, timeout=10,
                   env=clean_environ(TMUX_TMPDIR=folder, SHELL="/bin/sh", HF_TOKEN="users-own", **settings))
    yield settings
    subprocess.run(["tmux", "-S", f"{folder}/tmux-{os.getuid()}/default", "kill-server"], capture_output=True, timeout=10)
    shutil.rmtree(folder, ignore_errors=True)


def server_env():
    shown = subprocess.run(["tmux", "show-environment", "-g"], capture_output=True, text=True, check=True, timeout=10)
    return dict(line.split("=", 1) for line in shown.stdout.splitlines())


def env_in(pane, out):
    """The environment that a program gets in this pane."""
    subprocess.run(["tmux", "send-keys", "-t", pane, f"env > {out}.part && mv {out}.part {out}", "Enter"], check=True, timeout=10)
    deadline = time.time() + 15
    while not out.exists() and time.time() < deadline:
        time.sleep(0.05)
    return dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)


needs_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")


@needs_tmux
def test_an_agent_and_the_shell_get_none_of_its_settings(its_tmux_server, tmp_path):
    before = server_env()
    pane = route_helpers.create_tmux_claude_session("td-aaaa1111", str(tmp_path), "true", agent_id=AGENT)
    shell = terminal._ensure_shell_session()
    # The user opens another window in the session of the agent.
    window = subprocess.run(["tmux", "new-window", "-dP", "-F", "#{pane_id}", "-t", "td-aaaa1111:"],
                            capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    for name, target in (("agent", pane), ("shell", f"{shell}:"), ("window", window)):
        env = env_in(target, tmp_path / f"env-{name}")
        assert not its_tmux_server.keys() & env.keys(), name
        assert env["HF_TOKEN"] == "users-own"
        assert env.get("TIDIER_AGENT_ID") == (AGENT if name == "agent" else None)
        assert name != "agent" or env["PWD"] == str(tmp_path)
    # Its own agents still get what it left there, and nothing of ours.
    assert server_env() == before


@needs_tmux
def test_a_second_start_of_the_shell_leaves_the_running_one_alone(its_tmux_server, tmp_path):
    def pid():
        return subprocess.run(["tmux", "display-message", "-p", "-t", "tidier-shell:", "#{pane_pid}"],
                              capture_output=True, text=True, check=True, timeout=10).stdout
    terminal._ensure_shell_session()
    first = pid()
    assert route_helpers.new_tmux_session(terminal.SHELL_SESSION, str(tmp_path)).returncode != 0
    assert pid() == first


@needs_tmux
def test_startup_takes_only_our_own_out_of_the_server(its_tmux_server, monkeypatch):
    monkeypatch.setenv("LOG_DIR", "/srv/tidier/logs")
    monkeypatch.setenv("DISPLAY_DIR", "/srv/tidier/data/display")
    for name, value in (("DISPLAY_DIR", "/srv/tidier/data/display"), ("TIDIER_AGENT_ID", AGENT)):
        subprocess.run(["tmux", "set-environment", "-g", name, value], check=True, timeout=10)
    route_helpers.clean_tmux_server_env()
    left = server_env()
    assert {name: left.get(name) for name in its_tmux_server} == {**its_tmux_server, "DISPLAY_DIR": None}
    assert "TIDIER_AGENT_ID" not in left


@needs_tmux
def test_a_tmux_server_that_we_start_has_nothing_of_ours_for_its_agents(tmp_path, monkeypatch):
    folder = tempfile.mkdtemp(prefix="td-tmux-", dir="/tmp")
    ours = {**{name: "/srv/tidier" for name in its_settings("") if not name.startswith("XY")}, "TIDIER_PUBLIC_URL": "u",
            "TIDIER_AGENT_ID": AGENT, "TIDIER_HOOK_NONCE_MODE": "log", "NODE_CHANNEL_FD": "3", "MALLOC_ARENA_MAX": "2",
            "CC_MODEL": "m", "ANTHROPIC_BASE_URL": "it's $HOME \"x\""}
    (tmp_path / "dot-env").write_text("CC_MODEL=\nANTHROPIC_BASE_URL=\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(tmp_path / "dot-env"))
    for name, value in {**ours, "TMUX_TMPDIR": folder}.items():
        monkeypatch.setenv(name, value)
    try:
        pane = route_helpers.create_tmux_claude_session("td-aaaa1111", str(tmp_path), "true", agent_id=AGENT)
        assert not ours.keys() & server_env().keys()
        # Our own agents get what .env has for them.
        env = env_in(pane, tmp_path / "env")
        assert {name: ours[name] for name in ours.keys() & env.keys()} == {
            name: env[name] for name in ("CC_MODEL", "ANTHROPIC_BASE_URL", "TIDIER_AGENT_ID")}
    finally:
        subprocess.run(["tmux", "-S", f"{folder}/tmux-{os.getuid()}/default", "kill-server"], capture_output=True, timeout=10)
        shutil.rmtree(folder, ignore_errors=True)


def test_a_question_to_claude_gets_none_of_its_settings(tmp_path, monkeypatch):
    settings = its_settings(tmp_path)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    assert not settings.keys() & route_helpers.subprocess_clean_env().keys()


SHOW = """
import json, sys
sys.path.insert(0, "orchestrator")
import {module} as m
import config
print(json.dumps({{**{{n: getattr(config, n) for n in ("PORT", "BACKEND_HOST", "DB_PATH", "LOG_DIR", "BACKUP_DIR",
    "PROJECTS_DIR", "PROJECT_CONFIGS_PATH", "DISPLAY_DIR", "UPLOADS_DIR", "DROPBOX_SYNC_DIR", "CORS_ORIGINS")}}, **({more})}}))
"""


@pytest.fixture
def our_folder(tmp_path):
    """An installation of Tidier with a .env of its own."""
    root = tmp_path / "tidier"
    root.mkdir()
    for name in ("orchestrator", "brand.json"):
        (root / name).symlink_to(Path(brand.ROOT, name))
    (root / ".env").write_text(f"PORT=18440\nHOST_PROJECTS_DIR={tmp_path}/tidier-projects\nTIDIER_PUBLIC_URL=\n")
    return root


@pytest.mark.parametrize("module, more", [
    ("config", "{}"),
    ("mcp_server", "{'MCP_DB': m.DB_PATH, 'PROBE': m._probe_public_base(), 'DROPBOX': m._dropbox_sync_dir()}"),
    ("mcp_remote", "{'MCP_LOGS': m.LOG_DIR, 'STATE': m.STATE_DIR}"),
])
def test_scripts_and_the_mcp_server_in_a_pane_of_xylocopa_use_our_own(our_folder, tmp_path, module, more):
    env = clean_environ(**its_settings(tmp_path / "xylocopa"))
    done = subprocess.run([sys.executable, "-c", SHOW.format(module=module, more=more)], cwd=our_folder, env=env,
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout.splitlines()[-1])
    assert "xylocopa" not in done.stdout and got["PORT"] == 18440 and got["BACKEND_HOST"] == "127.0.0.1"
    assert got["DB_PATH"] == f"{our_folder}/data/orchestrator.db" and got["PROJECTS_DIR"] == f"{tmp_path}/tidier-projects"
    if module == "mcp_server":
        assert got["MCP_DB"] == got["DB_PATH"] and got["PROBE"] == "http://localhost:18440"


def test_settings_of_the_same_installation_or_set_by_hand_count():
    by_hand = {"DB_PATH": "/srv/copy.db", "PORT": "9000"}
    ours = {"DB_PATH": f"{brand.ROOT}/data/orchestrator.db", "PROJECT_CONFIGS_PATH": f"{brand.ROOT}/project-configs", "PORT": "9000"}
    for environ in (by_hand, ours):
        kept = dict(environ)
        own_env.drop_foreign(kept)
        assert kept == environ
    its = {**its_settings("/home/me/xylocopa"), "TIDIER_AGENT_ID": AGENT, "TIDIER_HOOK_NONCE": "n", "HF_TOKEN": "users-own"}
    own_env.drop_foreign(its)
    assert its.keys() == {"XY_AGENT_ID", "XY_HOOK_NONCE", "TIDIER_AGENT_ID", "TIDIER_HOOK_NONCE", "HF_TOKEN"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_pm2_hands_none_of_its_settings_on(tmp_path):
    for name in ("ecosystem.config.cjs", "brand.json"):
        shutil.copy(Path(brand.ROOT, name), tmp_path)
    (tmp_path / ".env").write_text("PORT=18440\nTIDIER_PUBLIC_URL=u\n")
    settings = its_settings(tmp_path / "xylocopa")
    script = "const {apps} = require('./ecosystem.config.cjs'); console.log(JSON.stringify({env: process.env, apps}))"
    done = subprocess.run(["node", "-e", script], cwd=tmp_path, capture_output=True, text=True, timeout=30, check=True,
                          env=clean_environ(HF_TOKEN="users-own", TIDIER_PUBLIC_URL="another", **settings))
    got = json.loads(done.stdout)
    # pm2 joins its own environment, which is this one, and that of the app.
    assert {name: got["env"][name] for name in (settings.keys() | {"TIDIER_PUBLIC_URL"}) & got["env"].keys()} == {
        "PORT": "18440", "TIDIER_PUBLIC_URL": "u"}
    assert got["env"]["HF_TOKEN"] == "users-own" and "xylocopa" not in json.dumps(got["apps"])
    assert "--port 18440" in got["apps"][0]["args"] and got["apps"][1]["args"].endswith("--port 8439")


def test_pm2_and_the_backend_know_the_same_places():
    text = Path(brand.ROOT, "ecosystem.config.cjs").read_text()
    assert set(re.findall(r"'(\w+)'", text.split("const PLACES = [")[1].split("]")[0])) == own_env.PLACES


@needs_tmux
def test_a_launch_puts_our_session_hook_back(its_tmux_server, tmp_path):
    """Xylocopa 0.21.0 puts its own list in place of the whole one when it starts."""
    settings = Path(os.environ["CLAUDE_HOME"], "settings.json")
    its_hook = {"hooks": [{"type": "command", "command": "/home/me/xylocopa/orchestrator/hooks/session-start.sh"}]}
    users = {"matcher": "startup", "hooks": [{"type": "command", "command": "/home/me/hello.sh"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"SessionStart": [its_hook, users], "Stop": [users]}}))
    for _ in range(2):  # the second time nothing changes
        route_helpers.create_tmux_claude_session("td-aaaa1111", str(tmp_path), "true", agent_id=AGENT)
        now = json.loads(settings.read_text())
        assert now["model"] == "opus" and now["hooks"]["Stop"] == [users]
        assert now["hooks"]["SessionStart"][:2] == [its_hook, users]
        (own,), = (group["hooks"] for group in now["hooks"]["SessionStart"][2:])
        assert os.path.basename(own["command"]) == "tidier-session-start.sh"
