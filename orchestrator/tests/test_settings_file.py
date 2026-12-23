"""Settings that Tidier shares with Claude Code and the user: nothing of theirs gets lost."""

import errno
import json
import os
import threading

import pytest

import session_cache
from routers import agents as agents_router
from settings_file import update_json


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("config.CLAUDE_HOME", str(tmp_path / ".claude"))
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / ".claude"))
    (tmp_path / ".claude").mkdir()
    return tmp_path


def read(path):
    return json.loads(path.read_text())


# ---- update_json ----

def test_keeps_the_rest_the_mode_and_a_link(tmp_path):
    real = tmp_path / "real.json"
    real.write_text('{"mine": "ü"}')
    real.chmod(0o640)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    assert update_json(str(link), lambda d: d.update(new=1) or True) is True
    assert read(real) == {"mine": "ü", "new": 1}
    assert link.is_symlink() and real.stat().st_mode & 0o777 == 0o640
    assert sorted(os.listdir(tmp_path)) == ["link.json", "real.json"]


def test_creates_the_file_and_its_folder(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    assert update_json(str(path), lambda d: d.update(a=1) or True) is True
    assert read(path) == {"a": 1}


def test_writes_nothing_without_a_change(tmp_path):
    path = tmp_path / "s.json"
    assert update_json(str(path), lambda d: False) is False
    assert not path.exists()


@pytest.mark.parametrize("content", [b"", b"\n", b'\xef\xbb\xbf{}'])
def test_an_empty_file_or_a_mark_at_its_start_is_no_obstacle(tmp_path, content):
    path = tmp_path / "s.json"
    path.write_bytes(content)
    assert update_json(str(path), lambda d: d.update(new=1) or True) is True
    assert read(path) == {"new": 1}


def test_a_read_only_file_stays_as_the_user_wants_it(tmp_path):
    path = tmp_path / ".mcp.json"
    path.write_text("{}")
    path.chmod(0o444)
    assert update_json(str(path), lambda d: d.update(new=1) or True) is False
    assert read(path) == {}


@pytest.mark.parametrize("content", ['{"mine": 1,}', "[1]", "null"])
def test_a_file_it_does_not_understand_stays(tmp_path, content):
    path = tmp_path / "s.json"
    path.write_text(content)
    assert update_json(str(path), lambda d: d.update(new=1) or True) is False
    assert path.read_text() == content


def test_a_failed_write_leaves_the_old_file_and_no_rest(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    path.write_text('{"mine": 1}')

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    assert update_json(str(path), lambda d: d.update(new=1) or True) is False
    assert read(path) == {"mine": 1} and os.listdir(tmp_path) == ["s.json"]


def test_a_file_that_cant_be_replaced_is_written_in_place(tmp_path, monkeypatch):
    """Mounted by itself, as in Docker. Without the hooks in it no agent starts."""
    path = tmp_path / "s.json"
    path.write_text('{"mine": 1, "long": "enough to leave a rest"}')

    def busy(*args):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(os, "replace", busy)
    assert update_json(str(path), lambda d: d.pop("long") and (d.update(new=1) or True)) is True
    assert read(path) == {"mine": 1, "new": 1} and os.listdir(tmp_path) == ["s.json"]


def test_a_file_in_a_read_only_folder_is_written_in_place(tmp_path):
    folder = tmp_path / ".claude"
    folder.mkdir()
    path = folder / "settings.json"
    path.write_text('{"mine": 1}')
    folder.chmod(0o555)
    try:
        assert update_json(str(path), lambda d: d.update(new=1) or True) is True
    finally:
        folder.chmod(0o755)
    assert read(path) == {"mine": 1, "new": 1}


def test_tries_again_when_asked(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    path.write_text('{"half')
    monkeypatch.setattr("time.sleep", lambda _: path.write_text('{"half": 1}'))
    assert update_json(str(path), lambda d: d.update(new=1) or True, attempts=2) is True
    assert read(path) == {"half": 1, "new": 1}


def test_a_reader_never_sees_half_a_file(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{}")
    stop, broken = threading.Event(), []

    def reader():
        while not stop.is_set():
            try:
                read(path)
            except ValueError as e:
                broken.append(e)

    thread = threading.Thread(target=reader)
    thread.start()
    for i in range(300):
        update_json(str(path), lambda d: d.update(n=i, long="x" * 20000) or True)
    stop.set()
    thread.join()
    assert broken == []


# ---- What Tidier writes ----

def test_other_session_hooks_of_the_user_stay(home):
    """The list used to be replaced at every start."""
    settings = home / ".claude" / "settings.json"
    mine = {"matcher": "startup", "hooks": [{"type": "command", "command": "~/bin/greet.sh"}]}
    old = {"hooks": [{"type": "command", "command": "/old/orchestrator/routers/../hooks/tidier-session-start.sh"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"SessionStart": [old, mine], "Stop": [mine]}}))

    agents_router._write_global_session_hook()
    written = read(settings)
    first, own = written["hooks"]["SessionStart"]
    assert first == mine and written["hooks"]["Stop"] == [mine] and written["model"] == "opus"
    assert os.path.isfile(own["hooks"][0]["command"])

    before = settings.stat()
    agents_router._write_global_session_hook()
    assert (settings.stat().st_ino, settings.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_unreadable_settings_are_not_replaced(home):
    """A stray comma used to cost the user the whole file."""
    settings = home / ".claude" / "settings.json"
    settings.write_text('{"model": "opus",}')
    session_cache.ensure_cleanup_disabled()
    agents_router._write_global_session_hook()
    assert settings.read_text() == '{"model": "opus",}'


@pytest.mark.parametrize("linked", [True, False])
def test_read_only_settings_get_the_hook_all_the_same(home, linked):
    """Without it no agent starts. Tools that manage the home folder link the
    file into a store where nothing can be written."""
    settings = home / ".claude" / "settings.json"
    real = settings
    if linked:
        (home / "store").mkdir()
        real = home / "store" / "settings.json"
        settings.symlink_to(real)
    real.write_text('{"model": "opus"}')
    real.chmod(0o444)
    if linked:
        (home / "store").chmod(0o555)
    agents_router._write_global_session_hook()
    session_cache.ensure_cleanup_disabled()
    written = read(settings)
    assert written["model"] == "opus" and written["hooks"]["SessionStart"] and written["cleanupPeriodDays"] == 36500
    if linked:
        assert read(real) == {"model": "opus"}
        (home / "store").chmod(0o755)


def test_cleanup_of_old_chats_is_switched_off(home):
    settings = home / ".claude" / "settings.json"
    settings.write_text('{"cleanupPeriodDays": 30, "model": "opus"}')
    session_cache.ensure_cleanup_disabled()
    assert read(settings) == {"cleanupPeriodDays": 36500, "model": "opus"}


def test_preflight_answers_the_dialogs_once(home):
    state = home / ".claude.json"
    state.write_text(json.dumps({"userID": "u", "projects": {
        "/other": {"hasTrustDialogAccepted": False},
        "/p": {"projectOnboardingSeenCount": 4, "allowedTools": ["x"]},
    }}))
    project = home / "p"
    project.mkdir()
    agents_router._preflight_claude_project("/p")
    written = read(state)
    assert written["userID"] == "u" and written["hasCompletedOnboarding"] is True
    assert written["projects"]["/other"] == {"hasTrustDialogAccepted": False}
    assert written["projects"]["/p"] == {
        "projectOnboardingSeenCount": 4, "allowedTools": ["x"],
        "hasTrustDialogAccepted": True, "hasTrustDialogHooksAccepted": True,
        "hasCompletedProjectOnboarding": True, "hasClaudeMdExternalIncludesApproved": True,
        "hasClaudeMdExternalIncludesWarningShown": True,
    }
    assert read(home / ".claude" / "settings.json") == {
        "skipDangerousModePermissionPrompt": True, "cleanupPeriodDays": 36500,
    }

    before = state.stat().st_mtime_ns
    agents_router._preflight_claude_project("/p")
    assert state.stat().st_mtime_ns == before


def test_a_linked_project_is_trusted_where_it_really_is(home):
    """Claude Code looks up the folder without links. Else it asks, and nobody answers."""
    (home / "real").mkdir()
    (home / "link").symlink_to(home / "real")
    agents_router._preflight_claude_project(str(home / "link"))
    projects = read(home / ".claude.json")["projects"]
    assert projects[os.path.realpath(home / "real")]["hasTrustDialogAccepted"] is True


def test_project_hooks_only_the_old_session_hook_goes(tmp_path):
    path = tmp_path / ".claude" / "settings.local.json"
    path.parent.mkdir()
    old = {"hooks": [{"type": "command", "command": "/x/orchestrator/hooks/tidier-session-start.sh"}]}
    mine = {"hooks": [{"type": "command", "command": "./setup.sh"}]}
    path.write_text(json.dumps({"hooks": {"SessionStart": [old, mine], "Notification": [mine]}}))
    agents_router._write_agent_hooks_config(str(tmp_path), approve_mcp_servers=True)
    written = read(path)
    assert written["hooks"]["SessionStart"] == [mine] and written["hooks"]["Notification"] == [mine]
    assert written["enableAllProjectMcpServers"] is True and "PreToolUse" in written["hooks"]


def test_mcp_entry_next_to_the_users_servers(tmp_path):
    path = tmp_path / ".mcp.json"
    path.write_text(json.dumps({"mcpServers": {"mine": {"command": "x"}, "agenthive": {"args": ["/gone.py"]}}}))
    agents_router._write_mcp_config(str(tmp_path))
    servers = read(path)["mcpServers"]
    assert servers["mine"] == {"command": "x"} and set(servers) == {"mine", "agenthive", "tidier"}

    servers["agenthive"] = servers.pop("tidier")  # our own server under the older name
    path.write_text(json.dumps({"mcpServers": servers}))
    agents_router._write_mcp_config(str(tmp_path))
    assert set(read(path)["mcpServers"]) == {"mine", "tidier"}
