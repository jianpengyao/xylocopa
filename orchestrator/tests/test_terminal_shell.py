"""/ws/terminal-shell: a shell not tied to any agent (routers/terminal.py).

Same auth as /ws/terminal/{id}: one-time ?ticket=, 4001 close codes and the
session watchdog (tests/test_auth_ws.py has the harness). The tmux side is
faked: _ensure_shell_session is stubbed and a socketpair stands in for the
tmux client's PTY.
"""

import os
import socket
import subprocess
import time

import pytest

import route_helpers
from routers import terminal
from tests.test_auth_ws import (  # noqa: F401 (Session is a fixture)
    Session,
    _FakeProc,
    _close_of,
    _connect,
    _new_session,
    _recv,
    _revoke,
    _ticket_http,
)


@pytest.fixture
def fake_shell(Session, monkeypatch):
    master, far = socket.socketpair()
    state = {"proc": _FakeProc(), "far": far, "ensured": 0, "spawned": []}

    def _ensure():
        state["ensured"] += 1
        return terminal.SHELL_SESSION

    def _spawn(session):
        state["spawned"].append(session)
        return state["proc"], master.detach()

    monkeypatch.setattr(terminal, "_ensure_shell_session", _ensure)
    monkeypatch.setattr(terminal, "_spawn_attach_client", _spawn)
    yield state
    far.close()


def test_shell_without_ticket_closes_4001_before_starting_a_shell(fake_shell):
    with _connect("/ws/terminal-shell") as ws:
        assert _close_of(ws) == (4001, "missing")
    with _connect("/ws/terminal-shell?ticket=tdt_bogus") as ws:
        assert _close_of(ws) == (4001, "invalid")
    assert fake_shell["ensured"] == 0
    assert fake_shell["spawned"] == []


def test_shell_attaches_to_the_shared_session_then_revoke_closes_4001(Session, fake_shell):
    token, sid = _new_session(Session)
    with _connect(f"/ws/terminal-shell?ticket={_ticket_http(token)}") as ws:
        fake_shell["far"].sendall(b"user@host:~$ ")
        msg = _recv(ws)
        assert msg["type"] == "websocket.send" and msg["bytes"] == b"user@host:~$ "

        ws.send_text('{"type": "input", "data": "ls\\r"}')
        fake_shell["far"].settimeout(5)
        assert fake_shell["far"].recv(64) == b"ls\r"

        ws.send_text('{"type": "ping"}')
        assert _recv(ws)["text"] == '{"type": "pong"}'
        _revoke(Session, sid)
        assert _close_of(ws) == (4001, "revoked")
    assert fake_shell["spawned"] == ["tidier-shell"]
    # Closing the socket only detaches the tmux client; the session lives on.
    deadline = time.time() + 5
    while not fake_shell["proc"].reaped and time.time() < deadline:
        time.sleep(0.05)
    assert fake_shell["proc"].reaped


def test_shell_start_failure_is_reported(Session, fake_shell, monkeypatch):
    def _fail():
        raise OSError("tmux new-session failed: no server")

    monkeypatch.setattr(terminal, "_ensure_shell_session", _fail)
    token, _sid = _new_session(Session)
    with _connect(f"/ws/terminal-shell?ticket={_ticket_http(token)}") as ws:
        msg = _recv(ws)
        assert msg["type"] == "websocket.send"
        assert "Could not start the shell session" in msg["text"]
        assert _close_of(ws)[0] == 1011
    assert fake_shell["spawned"] == []


def test_shell_session_name_is_not_an_agent_session():
    # td-/ah- sessions are agent sessions to cleanup and reconcile.
    assert not route_helpers.is_managed_tmux_session(terminal.SHELL_SESSION)
    assert route_helpers.tmux_session_to_agent_prefix(terminal.SHELL_SESSION) is None


class _FakeTmux:
    """subprocess.run stand-in: has-session answers from `alive`, new-session
    from `create_rc` (and then makes the session alive when it succeeded)."""

    def __init__(self, alive, create_rc=0, appears_anyway=False):
        self.alive = alive
        self.create_rc = create_rc
        self.appears_anyway = appears_anyway
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if cmd[1] == "has-session":
            return subprocess.CompletedProcess(cmd, 0 if self.alive else 1, b"", b"")
        if cmd[1] == "show-environment":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[1] == "new-session":
            if self.create_rc == 0 or self.appears_anyway:
                self.alive = True
            return subprocess.CompletedProcess(
                cmd, self.create_rc, "", "duplicate session: tidier-shell" if self.create_rc else "")
        raise AssertionError(f"unexpected tmux call {cmd}")


def test_ensure_shell_session_reuses_a_running_session(monkeypatch):
    tmux = _FakeTmux(alive=True)
    monkeypatch.setattr(terminal.subprocess, "run", tmux)
    assert terminal._ensure_shell_session() == "tidier-shell"
    assert [c[0][1] for c in tmux.calls] == ["has-session"]


def test_ensure_shell_session_starts_one_in_home(monkeypatch):
    tmux = _FakeTmux(alive=False)
    monkeypatch.setattr(terminal.subprocess, "run", tmux)
    monkeypatch.setenv("TMUX", "/tmp/tmux-1000/default,1,0")
    assert terminal._ensure_shell_session() == "tidier-shell"
    cmd, kwargs = tmux.calls[-1]
    assert cmd[:7] == ["tmux", "new-session", "-d", "-s", "tidier-shell", "-c", os.path.expanduser("~")]
    assert "TMUX" not in kwargs["env"]


def test_ensure_shell_session_tolerates_a_concurrent_create(monkeypatch):
    tmux = _FakeTmux(alive=False, create_rc=1, appears_anyway=True)
    monkeypatch.setattr(terminal.subprocess, "run", tmux)
    assert terminal._ensure_shell_session() == "tidier-shell"


def test_ensure_shell_session_raises_when_tmux_cannot_start_it(monkeypatch):
    tmux = _FakeTmux(alive=False, create_rc=1)
    monkeypatch.setattr(terminal.subprocess, "run", tmux)
    with pytest.raises(OSError, match="duplicate session"):
        terminal._ensure_shell_session()
