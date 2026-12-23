"""What send_tmux_message types into a real tmux pane."""

import subprocess
import time

import pytest

from agent_dispatcher import send_tmux_message


@pytest.fixture()
def pane(tmp_path):
    """A pane that writes to a file what it gets."""
    received = tmp_path / "received"
    subprocess.run(["tmux", "new-session", "-d", "-s", "typed", "-x", "200", f"cat > {received}"], check=True)
    yield received
    subprocess.run(["tmux", "kill-session", "-t", "typed"])


@pytest.mark.parametrize("text", [
    "SELECT 1;", "find . -exec ls {} \\;", "a;;", ";", "a; b", "- first point", "--help",
    "it's $HOME `id` \\n #{pane_id}", "修复登录;", "one\ntwo;",
])
def test_text_arrives_as_it_is(pane, text):
    time.sleep(0.2)
    assert send_tmux_message("typed", text)
    for _ in range(100):
        got = pane.read_text() if pane.exists() else ""
        if got.endswith("\n") and got.count("\n") > text.count("\n"):
            break
        time.sleep(0.05)
    assert got.rstrip("\n") == text
