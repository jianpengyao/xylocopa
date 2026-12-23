"""What agents and `claude -p` helpers inherit from the backend's environment
(route_helpers.private_env_vars): not its secrets, not another session's
identity. The tmux part runs a real tmux server on a private socket.
"""

import os
import shutil
import subprocess
import time

import pytest

import env_file
import route_helpers

SECRET = {"OPENAI_API_KEY": "s1", "VAPID_PRIVATE_KEY": "s2", "SOME_BOT_TOKEN": "s3",
          "TIDIER_RSS_LEAK_PROBE_URL": "s4"}
STALE = {"TIDIER_AGENT_ID": "old", "TIDIER_HOOK_NONCE": "old", "CLAUDE_CODE_SESSION_ID": "old",
         "CLAUDE_CODE_MESSAGING_TOKEN": "old", "NODE_CHANNEL_FD": "3", "NODE_CHANNEL_SERIALIZATION_MODE": "json"}
KEPT = {"ANTHROPIC_API_KEY": "k1", "AWS_SECRET_ACCESS_KEY": "k2", "CLAUDE_CONFIG_DIR": "k3",
        "CC_MODEL": "k4", "HF_TOKEN": "k5"}


@pytest.fixture(autouse=True)
def _environment(tmp_path, monkeypatch):
    env = tmp_path / "dot-env"
    # HF_TOKEN is the user's own, from the shell: not in .env, so it stays.
    in_file = {**SECRET, **{k: v for k, v in KEPT.items() if k != "HF_TOKEN"}}
    env.write_text("".join(f"{k}={v}\n" for k, v in in_file.items()))
    monkeypatch.setattr(env_file, "ENV_PATH", str(env))
    for name, value in {**SECRET, **STALE, **KEPT}.items():
        monkeypatch.setenv(name, value)


def test_helper_processes_get_no_secrets():
    env = route_helpers.subprocess_clean_env()
    assert not (SECRET.keys() | STALE.keys()) & env.keys()
    assert {k: env[k] for k in KEPT} == KEPT


@pytest.mark.skipif(shutil.which("tmux") is None, reason="needs tmux")
@pytest.mark.parametrize("server_running", [True, False])
def test_new_agent_session_gets_no_secrets(tmp_path, monkeypatch, server_running):
    """Whether an earlier backend started the server with everything in its
    environment, or launching the agent starts it."""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("SHELL", "/bin/sh")
    out = tmp_path / "pane-env"
    try:
        if server_running:
            subprocess.run(["tmux", "new-session", "-d", "-s", "earlier"], check=True, timeout=10)
            route_helpers.clean_tmux_server_env()
        route_helpers.create_tmux_claude_session(
            "agent", str(tmp_path), f"env > {out}.part && mv {out}.part {out}")
        deadline = time.time() + 15
        while not out.exists() and time.time() < deadline:
            time.sleep(0.05)
        names = {line.split("=", 1)[0] for line in out.read_text().splitlines()}
    finally:
        subprocess.run(["tmux", "kill-server"], capture_output=True, timeout=10)
    assert not (SECRET.keys() | STALE.keys()) & names
    assert KEPT.keys() <= names
