"""Compaction in a subagent must not change the agent that started it.

A workflow runs in the background while its agent waits for the user. When one
of its subagents compacted, the hooks came with the session_id of the agent, so
it was shown as EXECUTING, without a Stop hook to end that: messages stayed in
the queue, and the chat got a "Compacting context..." and a "CLI session
continued" each time.
"""

import http.server
import json
import os
import subprocess
import threading

import pytest

from models import Agent, AgentStatus, Message
from tests.test_idle_compact_status import (  # noqa: F401 (fixtures)
    SID, _cancel_watchdogs, _hook, _post_compact, _pre_compact, _session_start_compact, _settle, _stop,
    _user_prompt, compact_env,
)

SUBAGENT = {"agent_id": "a8189fa6f455878ac", "agent_type": "general-purpose"}


async def _tool_hook(client, event, **body):
    await _hook(client, "/api/hooks/agent-tool-activity", {"hook_event_name": event, **body})


async def _subagent_compacts(client):
    """The hooks of Claude Code 2.1.356, in their order."""
    await _tool_hook(client, "PreCompact", trigger="auto", custom_instructions=None, **SUBAGENT)
    await _tool_hook(client, "SubagentStop", agent_id="a08e35dc3f48deaf8", agent_type="",
                     last_assistant_message="<summary>\nread the files\n</summary>")
    await _hook(client, "/api/hooks/agent-post-compact", {
        "hook_event_name": "PostCompact", "trigger": "auto", "compact_summary": "summary", **SUBAGENT})


def _bubbles(aid):
    from database import SessionLocal
    db = SessionLocal()
    try:
        return [m.kind for m in db.query(Message).filter(Message.agent_id == aid)]
    finally:
        db.close()


@pytest.mark.anyio
@pytest.mark.parametrize("just_ended", [True, False])
async def test_resting_agent_stays_idle(client, compact_env, just_ended):  # noqa: F811
    """Also right after its turn, when an idle compaction can't be told apart."""
    aid = compact_env["mk_agent"](AgentStatus.IDLE)
    if just_ended:
        await _user_prompt(client)
        await _stop(client)
        from database import SessionLocal
        db = SessionLocal()
        db.get(Agent, aid).status = AgentStatus.IDLE  # the sync does that
        db.commit()
        db.close()
    for _ in range(2):
        await _subagent_compacts(client)
        await _settle()
        assert compact_env["status_of"](aid) == AgentStatus.IDLE
    ctx = compact_env["ad"]._sync_contexts[aid]
    assert not ctx.compact_notified and not ctx.compact_end_emitted
    assert "compact_start" not in _bubbles(aid)


@pytest.mark.anyio
async def test_working_agent_goes_on(client, compact_env):  # noqa: F811
    aid = compact_env["mk_agent"](AgentStatus.EXECUTING)
    await _subagent_compacts(client)
    await _settle()
    assert compact_env["status_of"](aid) == AgentStatus.EXECUTING
    assert compact_env["dispatched_at"] == []
    assert not compact_env["ad"]._sync_contexts[aid].compact_notified


@pytest.mark.anyio
async def test_own_compaction_beside_a_working_subagent(client, compact_env):  # noqa: F811
    """What the subagent does then isn't a sign that the compaction has failed."""
    aid = compact_env["mk_agent"](AgentStatus.IDLE)
    await _pre_compact(client, "auto")
    for event in ("PreToolUse", "PostToolUse"):
        await _tool_hook(client, event, tool_name="Read", tool_input={"file_path": "x"}, **SUBAGENT)
    assert compact_env["ad"]._sync_contexts[aid].compact_notified
    await _subagent_compacts(client)
    assert compact_env["status_of"](aid) == AgentStatus.EXECUTING
    await _session_start_compact(client)
    await _post_compact(client, "auto")
    await _settle()
    assert compact_env["status_of"](aid) == AgentStatus.IDLE
    assert _bubbles(aid).count("compact_start") == 1


@pytest.mark.anyio
async def test_turn_that_ends_beside_a_compaction(client, compact_env):  # noqa: F811
    """Claude Code can compute a summary while the turn goes on. The answer comes
    after the Stop hook, so the sync has to wait for it there, too."""
    aid = compact_env["mk_agent"](AgentStatus.EXECUTING)
    await _pre_compact(client, "auto")
    await _tool_hook(client, "PreToolUse", tool_name="Read", tool_input={"file_path": "x"}, **SUBAGENT)
    assert compact_env["ad"]._sync_contexts[aid].compact_notified
    await _stop(client)
    await _settle()
    assert not compact_env["ad"]._sync_contexts[aid].compact_notified
    assert "_post_stop_sync" in compact_env["flush_calls"]


@pytest.mark.parametrize("extra, sent", [({}, True), (SUBAGENT, False)])
def test_session_start_script(tmp_path, extra, sent):
    """The endpoint would rotate the session."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            self.send_response(200)
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    script = os.path.join(os.path.dirname(os.path.dirname(__file__)), "hooks", "tidier-session-start.sh")
    try:
        subprocess.run(["bash", script], input=json.dumps({"session_id": SID, "source": "compact", **extra}).encode(),
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TIDIER_PORT": str(server.server_port),
                            "TIDIER_AGENT_ID": "subcompact01"}, cwd=tmp_path, timeout=20, check=True)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ([{"session_id": SID, "source": "compact"}] if sent else [])
    assert not os.path.exists("/tmp/td-subcompact01.newsession")
