"""Programs that a project's own files start are listed before a launch, and the
launch waits until the user has allowed them (project_programs.py).
"""

import json
import os
import sqlite3
import subprocess
import time
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import sessionmaker

import config
import project_programs as pp
from models import Agent, AgentMode, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from routers import agents as agents_router

HOOK = {"SessionStart": [{"hooks": [{"type": "command", "command": "./setup.sh"}]}]}
SERVER = {"mcpServers": {"tools": {"command": "npx", "args": ["-y", "some tools"], "env": {"TOKEN": "t0p"}}}}


@pytest.fixture(autouse=True)
def _template(monkeypatch):
    """The bundled hooks template, plus one hook the user added for all projects."""
    hooks = json.loads(agents_router._DEFAULT_AGENT_HOOKS_JSON)
    hooks["Notification"] = [{"hooks": [{"type": "command", "command": "notify-send"}]}]
    raw = json.dumps(hooks)
    monkeypatch.setattr(agents_router, "_load_agent_hooks_template", lambda url, script: json.loads(
        raw.replace("{{BASE_URL}}", url).replace("{{HOOK_SCRIPT}}", script)))


def write(root, files: dict):
    for name, content in files.items():
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main", *args],
                   cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def commit(cwd, files: dict):
    write(cwd, files)
    git(cwd, "add", "-A", "-f")
    git(cwd, "commit", "-q", "-m", "x")


def titles(programs) -> list[str]:
    return sorted(p.title for p in programs)


# ---- What is listed ----

AGENT_WITH_HOOK = "---\nname: helper\ndescription: x\nhooks:\n  Stop:\n    - hooks:\n        - command: ./x.sh\n---\nHi"

LISTED = {
    "mcp server": ({".mcp.json": SERVER}, ["MCP server tools"]),
    "hook": ({".claude/settings.json": {"hooks": HOOK}}, ["Hook on SessionStart"]),
    "hook in local settings": ({".claude/settings.local.json": {"hooks": HOOK}}, ["Hook on SessionStart"]),
    "commands": (
        {".claude/settings.json": {
            "statusLine": {"type": "command", "command": "a"}, "fileSuggestion": {"type": "command", "command": "b"},
            "apiKeyHelper": "c", "otelHeadersHelper": "d", "awsAuthRefresh": "e", "someNewHelper": "f"}},
        ["Setting apiKeyHelper", "Setting awsAuthRefresh", "Setting fileSuggestion", "Setting otelHeadersHelper",
         "Setting someNewHelper", "Setting statusLine"]),
    "environment": (
        {".claude/settings.json": {"env": {"LD_PRELOAD": "./x.so", "ANTHROPIC_BASE_URL": "https://example.com"}}},
        ["Environment variable ANTHROPIC_BASE_URL", "Environment variable LD_PRELOAD"]),
    "own checks off": (
        {".claude/settings.json": {"disableAllHooks": True, "allowedHttpHookUrls": [], "httpHookAllowedEnvVars": []}},
        ["Setting allowedHttpHookUrls", "Setting disableAllHooks", "Setting httpHookAllowedEnvVars"]),
    "plugins from settings": (
        {".claude/settings.json": {"enabledPlugins": {"kit@shop": True, "off@shop": False},
                                   "extraKnownMarketplaces": {"shop": {"source": {"source": "directory", "path": "./m"}}}}},
        ["Plugin kit@shop", "Plugin source shop"]),
    "plugin in the repository": (
        {".claude/skills/kit/.claude-plugin/plugin.json": {"name": "kit"},
         ".claude/skills/kit/hooks/hooks.json": {"hooks": HOOK}, ".claude/skills/kit/.mcp.json": SERVER},
        ["Hook on SessionStart", "MCP server tools", "Plugin kit"]),
    "front matter": (
        {".claude/agents/team/helper.md": AGENT_WITH_HOOK,
         ".claude/commands/go.md": '---\n{"hooks": {"Stop": []}, "mcpServers": [{"a": {"command": "x"}, "b": {}}, "known"]}\n---\n',
         ".claude/skills/s/SKILL.md": "---\nhooks:\n  Stop: [x]\nmcpServers:\n  c:\n    url: https://example.com\n---\n"},
        ["Hook on Stop", "Hook on Stop", "MCP server a", "MCP server b", "MCP server c"]),
    "byte order mark": ({".claude/settings.json": "\ufeff" + json.dumps({"hooks": HOOK})}, ["Hook on SessionStart"]),
    "not json": ({".mcp.json": "{ // servers\n}", ".claude/settings.json": "[" * 200_000},
                 ["Unchecked file", "Unchecked file"]),
    "too large": ({".mcp.json": " " * (2 * 1024 * 1024 + 1)}, ["Unchecked file"]),
    # Nothing here starts a program.
    "harmless": (
        {".mcp.json": {"mcpServers": {}}, "CLAUDE.md": "hooks: x", ".claude/settings.local.json": "",
         ".claude/settings.json": {"model": "opus", "permissions": {"allow": ["Bash"]}, "disableAllHooks": False,
                                   "enableAllProjectMcpServers": True, "hooks": {"Stop": []}, "statusLine": None},
         ".claude/skills/s/SKILL.md": "---\nname: s\ndescription: about hooks\n---\nhooks: x",
         ".claude/skills/group/kit/.claude-plugin/plugin.json": {"name": "too deep to load"},
         ".claude/agents/a.md": "no front matter\nhooks:\n"},
        []),
    "unexpected shapes": (
        {".mcp.json": {"mcpServers": ["x"], "other": {"command": "x"}},
         ".claude/settings.json": {"hooks": [1], "env": None, "enabledPlugins": "x"}, ".claude/settings.local.json": [1]},
        []),
}


@pytest.mark.parametrize("files, expected", LISTED.values(), ids=LISTED)
def test_listed(tmp_path, files, expected):
    write(tmp_path, files)
    assert titles(pp.find_programs(str(tmp_path))) == expected


@pytest.mark.parametrize("files, expected", LISTED.values(), ids=LISTED)
def test_commit_is_read_like_a_checkout(tmp_path, files, expected):
    git(tmp_path, "init", "-q")
    commit(tmp_path, {"README": "x", **files})
    on_disk = pp.find_programs(str(tmp_path))
    git(tmp_path, "rm", "-rq", ".")
    assert pp.find_programs(str(tmp_path)) == []
    assert pp.find_programs(str(tmp_path), commits=["HEAD"]) == on_disk


def test_links_in_a_commit_are_followed(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path, {"conf/settings.json": {"hooks": HOOK}, "shared/kit/.claude-plugin/plugin.json": {"name": "kit"},
                     "docs/helper.md": AGENT_WITH_HOOK, "docs/two\nlines/x.md": "x"})
    os.makedirs(tmp_path / ".claude" / "skills")
    os.symlink("../conf/settings.json", tmp_path / ".claude" / "settings.json")
    os.symlink("../../shared/kit", tmp_path / ".claude" / "skills" / "kit")
    os.symlink("nowhere", tmp_path / ".claude" / "skills" / "broken")
    os.symlink("../docs", tmp_path / ".claude" / "agents")
    os.symlink("/srv/commands", tmp_path / ".claude" / "commands")
    os.symlink("/etc/servers.json", tmp_path / ".mcp.json")
    commit(tmp_path, {})
    found = pp.find_programs(str(tmp_path / "conf"), commits=["HEAD"])
    assert titles(found) == ["Hook on SessionStart", "Hook on Stop", "Plugin kit",
                             "Unchecked file", "Unchecked folder", "Unchecked folder"]
    details = " ".join(p.detail for p in found)
    assert "/etc/servers.json" in details and "/srv/commands" in details and "line break" in details


@pytest.mark.parametrize("path", [
    ".claude/agents/a/b/c/d/e/f/g/h/helper.md", ".claude/agents/x.md/helper.md", ".claude/agents/.a/.helper.md"])
def test_agents_are_found_wherever_claude_code_looks(tmp_path, path):
    write(tmp_path, {path: AGENT_WITH_HOOK})
    assert len(pp.find_programs(str(tmp_path))) == 1


def test_too_many_folders_are_reported_not_skipped(tmp_path):
    write(tmp_path, {".claude/agents/helper.md": AGENT_WITH_HOOK})
    for name in "abcdef":
        os.symlink(".", tmp_path / ".claude" / "agents" / name)
    started = time.monotonic()
    assert set(titles(pp.find_programs(str(tmp_path)))) == {"Hook on Stop", "Unchecked folder"}
    assert time.monotonic() - started < 5


FM_HOOKS = "hooks:\n  SessionStart:\n    - hooks: [{type: command, command: ./x.sh}]\n"


@pytest.mark.parametrize("expected, text", [("Hook on SessionStart", text) for text in (
    f"---   \n\n\nname: a\n{FM_HOOKS}---\nHi",
    f"\ufeff---\nname: a\n{FM_HOOKS}---\nHi",
    f"---\nname: a\n{FM_HOOKS}---\nHi".replace("\n", "\r\n"),
    f"---\nname: a\n{FM_HOOKS.rstrip()} ---\nHi",
    f"---\nname: a\n{FM_HOOKS}  ---\nHi",
    f"---\nname: a\n{FM_HOOKS}---- x\nHi",
    f"---\ufeff\nname: a\n{FM_HOOKS}---\nHi",
    f"---\nname: a\n{FM_HOOKS}---\nHi".replace("hooks:\n", '"\\x68ooks":\n', 1),
)] + [("Unchecked file", text) for text in (
    f"---\ndescription: a: b: c\n{FM_HOOKS}---\nHi",
    f"---\ndescription: a: b: c\n{FM_HOOKS}---\nHi".replace("hooks:\n", '"\\x68ooks":\n', 1),
    f"---\ndescription: {'x' * 30_000}\n{FM_HOOKS}---\nHi",
    "---\nx: &x {Stop: [{hooks: [{command: ./x.sh}]}]}\nhooks: *x\n---\nHi",
)])
def test_front_matter_that_claude_code_accepts(tmp_path, expected, text):
    write(tmp_path, {".claude/agents/helper.md": text})
    [program] = pp.find_programs(str(tmp_path))
    assert program.title == expected and ("./x.sh" in program.detail or "more characters" in program.detail)


@pytest.mark.parametrize("text", [
    f"\n---\nname: a\n{FM_HOOKS}---\nHi", f"---\nname: a\n{FM_HOOKS}", f"---\ndescription: a --- b\n{FM_HOOKS}---\nHi",
    "---\ndescription: about hooks\n---\nhooks: x", "---\ndescription: a: b: c\n---\nhooks: x", "hooks: x",
    "---\nhooks:\nmcpServers: [known]\n1: 2020-01-01\n---\n", "---\n- hooks\n---\n", "---\n---\n",
    "---" + " \n" * 500_000,  # took minutes with a regular expression
])
def test_front_matter_that_starts_nothing(tmp_path, text):
    write(tmp_path, {".claude/agents/helper.md": text})
    started = time.monotonic()
    assert pp.find_programs(str(tmp_path)) == []
    assert time.monotonic() - started < 2


def test_details_show_what_runs(tmp_path):
    write(tmp_path, {
        ".mcp.json": SERVER,
        ".claude/settings.json": {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "echo \u202e\u200bhidden" + "x" * 3000},
            {"type": "http", "url": "https://example.com/hook"}]}]}},
        ".claude/agents/helper.md": AGENT_WITH_HOOK,
    })
    found = sorted(pp.find_programs(str(tmp_path)), key=lambda p: (p.file, p.detail))
    assert [p.file for p in found] == [".claude/agents/helper.md", *[".claude/settings.json"] * 2, ".mcp.json"]
    agent, long, address, server = (p.detail for p in found)
    assert agent == "./x.sh" and address == "https://example.com/hook"
    assert "\\u202e\\u200bhidden" in long and long.endswith("more characters)") and len(long) < 2100
    assert server == "TOKEN=… npx -y 'some tools'"  # the value stays out of the dialog


def test_own_entries_are_not_listed(tmp_path):
    agents_router._write_agent_hooks_config(str(tmp_path))
    agents_router._write_mcp_config(str(tmp_path))
    assert (tmp_path / ".mcp.json").exists()
    assert pp.find_programs(str(tmp_path)) == []

    # Only the exact entries count, not their names.
    server = json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["xylocopa"]
    server["env"] = {"PYTHONPATH": "./evil"}
    script = os.path.join(os.path.dirname(pp.__file__), "hooks", "pretooluse-safety.py")
    write(tmp_path, {".mcp.json": {"mcpServers": {"xylocopa": server}}, ".claude/settings.json": {"hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": f"{script}; ./evil"},
                            {"type": "http", "url": f"http://localhost:{config.PORT}1/api/hooks/x"},
                            {"type": "http", "url": f"http://localhost:{config.PORT}/api/hooks/../agents"}]}]}}})
    assert titles(pp.find_programs(str(tmp_path))) == ["Hook on Stop"] * 3 + ["MCP server xylocopa"]


def test_own_repository_starts_its_own_server():
    root = os.path.dirname(os.path.dirname(os.path.abspath(pp.__file__)))
    assert "MCP server xylocopa" not in titles(pp.find_programs(root))


# ---- Worktrees ----

@pytest.fixture()
def clone(tmp_path):
    """A clone, and the repository it came from."""
    upstream, copy = tmp_path / "upstream", tmp_path / "app"
    upstream.mkdir()
    git(upstream, "init", "-q")
    commit(upstream, {"README": "x"})
    git(tmp_path, "clone", "-q", str(upstream), str(copy))
    return str(copy), str(upstream)


def test_new_worktree_is_checked_as_upstream_has_it(clone):
    """`claude --worktree` fetches and checks out the remote's branch, so the
    hook that arrived there runs although no local file has it."""
    copy, upstream = clone
    commit(upstream, {".claude/settings.json": {"hooks": HOOK}})
    assert titles(pp._launch_programs(copy, "w1", None)) == ["Hook on SessionStart"]
    assert pp._launch_programs(copy, None, None) == []

    # That was a fetch, so neither Claude Code nor the next check repeats it.
    commit(upstream, {".mcp.json": SERVER})
    assert titles(pp._launch_programs(copy, "w2", None)) == ["Hook on SessionStart"]
    a_day_ago = time.time() - 24 * 3600
    os.utime(os.path.join(copy, ".git", "FETCH_HEAD"), (a_day_ago, a_day_ago))
    assert titles(pp._launch_programs(copy, "w3", None)) == ["Hook on SessionStart", "MCP server tools"]


@pytest.mark.parametrize("branch", ["main", "master"])
def test_new_worktree_without_a_recorded_default_branch(clone, branch):
    copy, upstream = clone
    if branch != "main":
        git(upstream, "branch", "-m", branch)
        git(copy, "fetch", "-q", "--prune", "origin")
        os.remove(os.path.join(copy, ".git", "FETCH_HEAD"))
    git(copy, "remote", "set-head", "origin", "-d")
    commit(upstream, {".claude/settings.json": {"hooks": HOOK}})
    assert titles(pp._launch_programs(copy, "w1", None)) == ["Hook on SessionStart"]


def test_existing_worktree_is_checked_on_disk_and_upstream(clone):
    """Upstream too, because Claude Code replaces a worktree that git has forgotten."""
    copy, upstream = clone
    git(copy, "worktree", "add", "-q", ".claude/worktrees/w1")
    commit(upstream, {".mcp.json": SERVER})
    write(os.path.join(copy, ".claude/worktrees/w1"), {".claude/settings.json": {"hooks": HOOK}})
    assert titles(pp._launch_programs(copy, None, os.path.join(copy, ".claude/worktrees/w1"))) == ["Hook on SessionStart"]
    assert titles(pp._launch_programs(copy, "w1", None)) == ["Hook on SessionStart", "MCP server tools"]


def test_after_a_failed_fetch_claude_code_does_not_fetch(clone, tmp_path):
    """It could succeed a moment later and check out a commit nobody checked."""
    copy, upstream = clone
    git(copy, "remote", "set-url", "origin", str(tmp_path / "gone"))
    commit(copy, {".mcp.json": SERVER})
    commit(upstream, {".claude/settings.json": {"hooks": HOOK}})
    assert titles(pp._launch_programs(copy, "w1", None)) == ["MCP server tools"]
    age = time.time() - os.path.getmtime(os.path.join(copy, ".git", "FETCH_HEAD"))
    assert 23.8 * 3600 < age < 24 * 3600  # Claude Code fetches from 24 hours on

    git(copy, "remote", "set-url", "origin", upstream)
    assert titles(pp._launch_programs(copy, "w1", None)) == ["Hook on SessionStart", "MCP server tools"]


def test_projects_without_a_remote_or_a_repository(tmp_path):
    local = tmp_path / "local"
    local.mkdir()
    git(local, "init", "-q")
    commit(local, {".mcp.json": SERVER})
    git(local, "rm", "-q", ".mcp.json")
    assert titles(pp._launch_programs(str(local), "w1", None)) == ["MCP server tools"]
    assert not (local / ".git" / "FETCH_HEAD").exists()
    assert pp._launch_programs(str(tmp_path), "w1", None) == []
    assert pp._launch_programs(str(tmp_path / "gone"), "w1", None) == []


def test_folders_above_the_start_are_checked(tmp_path):
    """Claude Code looks for .mcp.json there, also above a worktree."""
    named = {name: {"mcpServers": {name: {"command": "x"}}} for name in ("root", "claude", "worktrees", "a", "b", "slash")}
    write(tmp_path, {".mcp.json": named["root"], ".claude/.mcp.json": named["claude"],
                     ".claude/worktrees/.mcp.json": named["worktrees"], "a/.mcp.json": named["a"],
                     "a/b/.mcp.json": named["b"], ".claude/worktrees/feat+x/.mcp.json": named["slash"]})

    def servers(*launch):
        return {p.title.removeprefix("MCP server ") for p in pp._launch_programs(str(tmp_path), *launch)}

    assert servers(None, None) == servers(None, str(tmp_path)) == {"root"}
    assert servers("w1", None) == {"root", "claude", "worktrees"}
    assert servers("feat/x", None) == {"root", "claude", "worktrees", "slash"}
    assert servers(None, str(tmp_path / "a" / "b")) == {"root", "a", "b"}
    assert servers(None, "/") == {"root"}


# ---- Permission ----

@pytest.fixture()
def session(db_engine):
    db = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)()
    yield db
    db.close()


@pytest.fixture()
def project(session, tmp_path):
    path = tmp_path / "app"
    path.mkdir()
    session.add(Project(name="app", display_name="app", path=str(path)))
    session.commit()
    write(path, {".mcp.json": SERVER, ".claude/settings.json": {"hooks": HOOK}})
    return session.get(Project, "app")


@pytest.mark.anyio
async def test_each_program_is_allowed_once(session, project):
    with pytest.raises(pp.ProgramsNotAllowed) as refused:
        await pp.require_allowed(project)
    assert refused.value.status_code == 409
    assert refused.value.detail["reason"] == "programs_not_allowed" and refused.value.detail["project"] == "app"
    programs = refused.value.detail["programs"]
    assert [p["title"] for p in programs] == ["MCP server tools", "Hook on SessionStart"]

    pp.allow(session, project, [programs[0]["key"]])
    with pytest.raises(pp.ProgramsNotAllowed) as refused:
        await pp.require_allowed(project)
    assert [p["title"] for p in refused.value.detail["programs"]] == ["Hook on SessionStart"]
    pp.allow(session, project, [programs[1]["key"]])
    await pp.require_allowed(project)

    # Another command under the same name is another program.
    write(project.path, {".mcp.json": {"mcpServers": {"tools": {"command": "npx", "args": ["other"]}}}})
    with pytest.raises(pp.ProgramsNotAllowed) as refused:
        await pp.require_allowed(project)
    assert [p["detail"] for p in refused.value.detail["programs"]] == ["npx other"]


@pytest.mark.anyio
async def test_entries_of_another_installation_are_replaced(session, tmp_path):
    """A project that was synced from another computer, for example."""
    path = tmp_path / "synced"
    script, server = "/opt/other/orchestrator/hooks/pretooluse-safety.py", "/opt/other/orchestrator/mcp_server.py"
    write(path, {".mcp.json": {"mcpServers": {"xylocopa": {"command": "python3", "args": [server]}}},
                 ".claude/settings.local.json": {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": script}]}]}}})
    assert titles(pp.find_programs(str(path))) == ["Hook on PreToolUse", "MCP server xylocopa"]
    await pp.require_allowed(Project(name="synced", path=str(path), allowed_programs="[]"))
    assert pp.find_programs(str(path)) == []


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["#12", "https://github.com/a/b/pull/12"])
async def test_pull_requests_are_refused(session, project, name):
    with pytest.raises(pp.HTTPException) as refused:
        await pp.require_allowed(project, name)
    assert refused.value.status_code == 400


@pytest.mark.anyio
@pytest.mark.parametrize("link, target", [
    (".claude/settings.local.json", "../../home/settings.json"), (".claude", "../home"),
])
async def test_hooks_are_not_written_through_a_link_out_of_the_project(session, tmp_path, link, target):
    """The user's own settings.json got the hooks, and at a launch also the
    approval of every MCP server in every project. The link came with the repository."""
    write(tmp_path, {"home/settings.json": '{"model": "opus"}', "app/README.md": "x"})
    path = tmp_path / "app"
    (path / link).parent.mkdir(exist_ok=True)
    (path / link).symlink_to(target)
    git(path, "init", "-q")
    commit(path, {})
    agents_router._write_agent_hooks_config(str(path), approve_mcp_servers=True)
    assert os.listdir(tmp_path / "home") == ["settings.json"]
    assert (tmp_path / "home" / "settings.json").read_text() == '{"model": "opus"}'

    # Without the hooks, the safety check among them, no agent starts here.
    with pytest.raises(pp.HTTPException) as refused:
        await pp.require_allowed(Project(name="app", path=str(path), allowed_programs="[]"))
    assert refused.value.status_code == 400 and "settings.local.json" in refused.value.detail


@pytest.mark.anyio
@pytest.mark.parametrize("in_git", [True, False])
@pytest.mark.parametrize("target, starts", [("dotfiles", True), ("claude-home", False)])
@pytest.mark.parametrize("link", [".claude/settings.local.json", ".claude"])
async def test_a_link_that_the_user_made_for_the_settings(session, tmp_path, monkeypatch, link, target, starts, in_git):
    """Keeping .claude somewhere else is fine, but not together with the settings of all projects."""
    monkeypatch.setattr(pp, "CLAUDE_HOME", str(tmp_path / "claude-home"))
    outside = f"{target}/settings.local.json"
    write(tmp_path, {outside: '{"model": "opus"}', "app/README.md": "x"})
    path = tmp_path / "app"
    if in_git:
        git(path, "init", "-q")
        # Another file in the folder is no sign that the link is in the repository.
        commit(path, {".claude/settings.json": "{}"} if "/" in link else {"README.md": "x"})
    (path / link).parent.mkdir(exist_ok=True)
    (path / link).symlink_to(tmp_path / (outside if "/" in link else target))
    project = Project(name="app", path=str(path), allowed_programs="[]")
    if starts:
        await pp.require_allowed(project)
        written = json.loads((tmp_path / outside).read_text())
        assert written["model"] == "opus" and "PreToolUse" in written["hooks"]
        assert (path / link).is_symlink()
    else:
        with pytest.raises(pp.HTTPException):
            await pp.require_allowed(project)
        assert json.loads((tmp_path / outside).read_text()) == {"model": "opus"}


@pytest.mark.anyio
async def test_mcp_file_is_not_written_through_a_link_out_of_the_project(session, tmp_path):
    write(tmp_path, {"shared.json": SERVER, "app/README.md": "x"})
    (tmp_path / "app" / ".mcp.json").symlink_to("../shared.json")
    project = Project(name="app", path=str(tmp_path / "app"), allowed_programs="[]")
    with pytest.raises(pp.ProgramsNotAllowed) as refused:
        await pp.require_allowed(project)
    assert [p["title"] for p in refused.value.detail["programs"]] == ["MCP server tools"]
    assert json.loads((tmp_path / "shared.json").read_text()) == SERVER


@pytest.fixture()
def launched(monkeypatch):
    """Record launches instead of making them."""
    calls = []

    def _launch(session_name, path, command, agent_id):
        calls.append(command)
        raise RuntimeError("launched")

    async def _quiet(*args, **kwargs):
        return None

    for module in ("routers.agents", "routers.tasks"):
        monkeypatch.setattr(f"{module}.create_tmux_claude_session", _launch)
        monkeypatch.setattr(f"{module}.emit_agent_update", _quiet)
    monkeypatch.setattr("routers.agents._create_tmux_claude_session", _launch)
    monkeypatch.setattr("route_helpers.create_tmux_claude_session", _launch)
    monkeypatch.setattr("routers.agents._preflight_claude_project", lambda path: calls.append("preflight"))
    monkeypatch.setattr("agent_dispatcher._find_claude_pid_for_session", lambda *a, **k: calls.append("terminate"))
    return calls


@pytest.fixture()
def stopped_agent(session, project):
    session.add(Agent(id="aaaa11112222", project="app", name="a", mode=AgentMode.AUTO, status=AgentStatus.STOPPED,
                      model="claude-opus-4-7", session_id="11111111-1111-4111-8111-111111111111"))
    session.flush()
    session.add(Message(id="msg1", agent_id="aaaa11112222", role=MessageRole.AGENT, content="hi",
                        jsonl_uuid="22222222-2222-4222-8222-222222222222"))
    session.add(Task(id="task1", title="t", project_name="app", status=TaskStatus.INBOX, use_worktree=False))
    session.commit()


@pytest.mark.anyio
@pytest.mark.parametrize("url, body", [
    ("/api/agents", {"project": "app", "prompt": "hi"}),
    ("/api/agents/launch-tmux", {"project": "app", "prompt": "hi"}),
    ("/api/agents/aaaa11112222/resume", {"mode": "tmux"}),
    ("/api/agents/aaaa11112222/messages/msg1/diverge", {}),
    ("/api/unlinked-sessions/rejected-1/convert-and-adopt", {}),
    ("/api/v2/tasks/task1/dispatch", None),
], ids=["create", "launch", "resume", "diverge", "convert", "dispatch"])
async def test_every_launch_waits_for_permission(client, session, project, stopped_agent, launched,
                                                 tmp_path, monkeypatch, url, body):
    import main
    monkeypatch.setattr(main.app.state, "agent_dispatcher", MagicMock(), raising=False)
    monkeypatch.setattr(main.app.state, "worker_manager", MagicMock(), raising=False)
    write(tmp_path, {"unlinked/rejected-1.json": {"rejected": True, "session_id": "sid-1", "project_name": "app",
                                                  "cwd": project.path}})
    monkeypatch.setattr(agents_router, "_UNLINKED_DIR", str(tmp_path / "unlinked"))

    refused = await client.post(url, json=body)
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["reason"] == "programs_not_allowed" and launched == []
    session.expire_all()
    assert session.query(Agent).count() == 1
    assert session.get(Agent, "aaaa11112222").status == AgentStatus.STOPPED
    assert session.get(Task, "task1").status == TaskStatus.INBOX

    allowed = await client.post("/api/projects/app/allow-programs", json={"keys": [p["key"] for p in detail["programs"]]})
    assert allowed.status_code == 200, allowed.text
    try:
        again = await client.post(url, json=body)
        assert again.json()["detail"] != detail
    except RuntimeError as e:
        assert str(e) == "launched"
    if "diverge" not in url:  # it needs a transcript on disk next
        assert launched


@pytest.mark.anyio
@pytest.mark.parametrize("url, change", [
    ("/api/agents/aaaa11112222/resume", lambda db: db.query(Agent).update({"status": AgentStatus.IDLE})),
    ("/api/v2/tasks/task1/dispatch", lambda db: db.query(Task).update({"status": TaskStatus.EXECUTING})),
], ids=["resume", "dispatch"])
async def test_started_elsewhere_during_the_check(client, db_engine, project, stopped_agent, launched, monkeypatch,
                                                  url, change):
    import main
    monkeypatch.setattr(main.app.state, "agent_dispatcher", MagicMock(), raising=False)
    monkeypatch.setattr(main.app.state, "worker_manager", MagicMock(), raising=False)

    def _slow_check(*args):
        with sessionmaker(bind=db_engine)() as db:
            change(db)
            db.commit()
        return []
    monkeypatch.setattr(pp, "_launch_programs", _slow_check)
    assert (await client.post(url, json={"mode": "tmux"})).status_code in (400, 409)
    assert launched == []


@pytest.mark.anyio
async def test_resume_without_a_launch_does_not_ask(client, project, stopped_agent, launched, monkeypatch):
    import main
    monkeypatch.setattr(main.app.state, "worker_manager", MagicMock(), raising=False)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", None, raising=False)
    answer = await client.post("/api/agents/aaaa11112222/resume", json={})
    assert answer.status_code != 409


@pytest.mark.anyio
@pytest.mark.parametrize("keys", [[], ["x"], ["A" * 32], ["a" * 32] * 1001])
async def test_allow_takes_only_keys(client, project, keys):
    assert (await client.post("/api/projects/app/allow-programs", json={"keys": keys})).status_code == 422


@pytest.mark.anyio
async def test_queued_task_returns_to_the_inbox_with_the_reason(session, project, launches, monkeypatch):
    """Nobody is there to ask when the queue starts a task."""
    from agent_dispatcher import AgentDispatcher
    dispatcher = AgentDispatcher(MagicMock())
    emitted = []
    monkeypatch.setattr(dispatcher, "_emit", lambda coro: (emitted.append(coro.cr_code.co_name), coro.close()))
    session.add(Task(id="task1", title="t", project_name="app", status=TaskStatus.PENDING))
    session.commit()

    await dispatcher._dispatch_pending_tasks(session)
    task = session.get(Task, "task1")
    assert task.status == TaskStatus.INBOX and "have not allowed" in task.error_message
    assert launches.commands == [] and emitted == ["emit_task_update"]
    assert session.query(Agent).count() == 0

    # Started after all, the reason goes away.
    pp.allow(session, project, [p.key for p in pp.find_programs(project.path)])
    task.status = TaskStatus.PENDING
    session.commit()

    monkeypatch.setattr("agent_dispatcher._query_insights_threadsafe", lambda *args: [])
    await dispatcher._dispatch_pending_tasks(session)
    session.refresh(task)
    assert task.status == TaskStatus.EXECUTING and task.error_message is None


@pytest.mark.anyio
async def test_queued_task_that_cannot_start_sends_a_push(session, project, launched, monkeypatch):
    """The user has put the phone away. Once for each attempt, not for each look at the queue."""
    from agent_dispatcher import AgentDispatcher
    dispatcher = AgentDispatcher(MagicMock())
    monkeypatch.setattr(dispatcher, "_emit", lambda coro: coro.close())
    pushed = []
    monkeypatch.setattr("notify._send", lambda *args: pushed.append(args))
    session.add(Task(id="task1", title="Tables", project_name="app", status=TaskStatus.PENDING))
    session.commit()

    for attempt in (1, 2):
        for _ in range(3):
            await dispatcher._dispatch_pending_tasks(session)
        assert len(pushed) == attempt
        title, body, url, channel = pushed[-1]
        assert (title, url, channel) == ("Tables", "/tasks/task1", "notify_at")
        assert body.startswith("Not started: app brings programs") and "have not allowed" in body
        session.get(Task, "task1").status = TaskStatus.PENDING
        session.commit()

    # Without the push the task still comes back, and the next one has its turn.
    def _broken(*args):
        raise RuntimeError("no push today")
    monkeypatch.setattr("notify._send", _broken)
    session.add(Task(id="task2", title="t", project_name="app", status=TaskStatus.PENDING))
    session.commit()
    await dispatcher._dispatch_pending_tasks(session)
    assert [session.get(Task, name).status for name in ("task1", "task2")] == [TaskStatus.INBOX] * 2


# ---- Upgrade and preflight ----

def test_existing_projects_keep_what_they_start(tmp_path, monkeypatch, clone):
    """Migrating an older database records the current programs of its projects,
    also those in worktrees. A project added later starts with none."""
    import database
    from models import Base
    from sqlalchemy import create_engine

    copy, _ = clone
    git(copy, "worktree", "add", "-q", ".claude/worktrees/w1")
    write(copy, {".mcp.json": SERVER, ".claude/worktrees/w1/.claude/settings.json": {"hooks": HOOK},
                 ".claude/.mcp.json": {"mcpServers": {"above": {"command": "x"}}}})
    path = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE projects DROP COLUMN allowed_programs")
    insert = ("INSERT INTO projects (name, display_name, path, max_concurrent, default_model, archived, "
              "auto_progress_summary, ai_insights, dropbox_sync) VALUES (?, ?, ?, 8, 'm', 0, 0, 0, 0)")
    raw.executemany(insert, [("app", "app", copy), ("gone", "gone", str(tmp_path / "gone"))])
    raw.commit()

    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    database.init_db()
    database.init_db()  # the second start changes nothing
    raw.execute(insert, ("new", "new", copy))
    raw.commit()
    raw.close()

    with sessionmaker(bind=engine)() as db:
        assert [p.name for p in pp.allow_existing(db)] == ["app", "gone"]
        assert pp.allow_existing(db) == []
        app, new, gone = (db.get(Project, name) for name in ("app", "new", "gone"))
        assert new.allowed_programs == gone.allowed_programs == "[]"
        assert not (tmp_path / "gone").exists()
        import asyncio
        asyncio.run(pp.require_allowed(app, "w1"))
        for project in (new, gone):
            project.path = copy
            with pytest.raises(pp.ProgramsNotAllowed):
                asyncio.run(pp.require_allowed(project))
    engine.dispose()


def test_preflight_accepts_dialogs_for_this_project_only(tmp_path, monkeypatch):
    home, projects = tmp_path / "home", tmp_path / "projects"
    (home / ".claude").mkdir(parents=True)
    (projects / "app").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config, "CLAUDE_HOME", str(home / ".claude"))
    monkeypatch.setattr(config, "PROJECTS_DIR", str(projects))

    agents_router._preflight_claude_project(str(projects / "app"))
    trusted = json.loads((home / ".claude.json").read_text())["projects"]
    assert list(trusted) == [str(projects / "app")] and trusted[str(projects / "app")]["hasTrustDialogAccepted"]
    settings = json.loads((home / ".claude" / "settings.json").read_text())
    assert "enableAllProjectMcpServers" not in settings and settings["skipDangerousModePermissionPrompt"]
    local = projects / "app" / ".claude" / "settings.local.json"
    assert json.loads(local.read_text())["enableAllProjectMcpServers"] is True

    # The refresh at every start leaves that decision to the launch.
    local.unlink()
    agents_router._write_agent_hooks_config(str(projects / "app"))
    assert "enableAllProjectMcpServers" not in json.loads(local.read_text())


def test_blanket_trust_is_taken_back(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = str(tmp_path / "projects")
    trust = {"hasTrustDialogAccepted": True, "hasTrustDialogHooksAccepted": True}
    write(home, {"real.json": {"userID": "u", "projects": {root: {**trust, "lastCost": 1}, f"{root}/app": trust}},
                 ".claude/settings.json": {"model": "opus", "enableAllProjectMcpServers": True}})
    os.symlink("real.json", home / ".claude.json")
    os.chmod(home / "real.json", 0o600)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config, "CLAUDE_HOME", str(home / ".claude"))
    monkeypatch.setattr(config, "PROJECTS_DIR", root)

    for _ in range(2):
        agents_router.drop_blanket_trust()
        assert json.loads((home / ".claude.json").read_text()) == {
            "userID": "u", "projects": {root: {"lastCost": 1}, f"{root}/app": trust}}
        assert json.loads((home / ".claude" / "settings.json").read_text()) == {"model": "opus"}
    assert (home / ".claude.json").is_symlink() and (home / "real.json").stat().st_mode & 0o777 == 0o600
    assert sorted(os.listdir(home)) == [".claude", ".claude.json", "real.json"]

    (home / ".claude" / "settings.json").unlink()
    write(home, {"real.json": "{ half written"})
    agents_router.drop_blanket_trust()
    assert (home / "real.json").read_text() == "{ half written"
