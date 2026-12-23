"""How full the context of an agent is, and with what: the numbers at the top of
the chat, from the last answer in the session file and the files of the project."""

import json
from pathlib import Path

import pytest

from context.constants import MCP_DEFAULT_ESTIMATE, MCP_SERVER_ESTIMATES, SYSTEM_OVERHEAD_BASE
from models import Agent, AgentStatus, Project
from session_cache import session_source_dir

URL = "/api/agents/aaaa11112222/context-usage"


def _answer(tokens, model="claude-opus-5-6", time="10:00", **more):
    """Three kinds of tokens are in the context. The output comes on top only with the next prompt."""
    return {"type": "assistant", "timestamp": time, "message": {"role": "assistant", "model": model, "usage": {
        "input_tokens": 7, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": tokens - 1007,
        "output_tokens": 50_000}, **more}}


def _error():
    """What Claude Code writes itself, when the API can't be reached or the user has reached a limit."""
    return {"type": "assistant", "timestamp": "11:00", "isApiErrorMessage": True, "message": {
        "role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "API Error"}],
        "usage": {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}}


PROMPT = {"type": "user", "message": {"role": "user", "content": "Fix it"}}


@pytest.fixture()
def agent(db_session, tmp_path, monkeypatch):
    """agent.says(entries) writes its session file."""
    monkeypatch.setattr("session_cache.CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = tmp_path / "app"
    path.mkdir()
    db_session.add(Project(name="app", display_name="App", path=str(path)))
    db_session.flush()
    agent = Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.IDLE, session_id="sid")
    db_session.add(agent)
    db_session.commit()

    def says(*entries, folder=path):
        file = Path(session_source_dir(str(folder))) / "sid.jsonl"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("".join((e if isinstance(e, str) else json.dumps(e)) + "\n" for e in entries))
    agent.says, agent.path = says, path
    return agent


@pytest.mark.anyio
@pytest.mark.parametrize("entries, total, limit, percent", [
    ([PROMPT, _answer(100_000), PROMPT, _answer(250_000), PROMPT], 250_000, 1_000_000, 25.0),
    ([_answer(50_000, "claude-haiku-4-5-20260101")], 50_000, 200_000, 25.0),
    ([_answer(50_000, "claude-new-9")], 50_000, 200_000, 25.0),
    ([_answer(50_000), '{"type": "assistant", "mess', "", "[]", {"type": "assistant", "message": "x"}], 50_000, 1_000_000, 5.0),
    # Showed an empty context until the next answer
    ([_answer(900_000), PROMPT, _error()], 900_000, 1_000_000, 90.0),
    # Longer than the part that is read at once
    ([_answer(50_000), {**PROMPT, "x": "ü" * 100_000}], 50_000, 1_000_000, 5.0),
])
async def test_how_full(client, agent, entries, total, limit, percent):
    agent.says(*entries)
    usage = (await client.get(URL)).json()
    assert (usage["total"], usage["limit"], usage["percent"], usage["has_data"]) == (total, limit, percent, True)
    assert usage["free"] == limit - total and usage["session_id"] == "sid"


@pytest.mark.anyio
@pytest.mark.parametrize("entries", [None, [], [PROMPT], [_error()]])
async def test_before_the_first_answer(client, agent, entries):
    if entries is not None:
        agent.says(*entries)
    usage = (await client.get(URL)).json()
    assert (usage["has_data"], usage["total"], usage["components"]) == (False, 0, [])


@pytest.mark.anyio
async def test_an_agent_in_a_worktree(client, db_session, agent):
    agent.worktree = "one"
    db_session.commit()
    agent.says(_answer(100_000), folder=agent.path / ".claude" / "worktrees" / "one")
    assert (await client.get(URL)).json()["total"] == 100_000


@pytest.mark.anyio
async def test_what_it_is_full_of(client, agent, tmp_path):
    for name, text in (("app/CLAUDE.md", "x" * 60_000), ("home/.claude/CLAUDE.md", "Be brief."), ("app/AGENT.md", ""),
                       ("app/.claude/agents/tester.md", "---\nname: tester\n---\n" + "x" * 9000),
                       ("home/.claude/agents/writer.md", "---\nname: writer\n---\n"), ("app/.claude/agents/notes.md", "No head"),
                       ("app/.mcp.json", '{"mcpServers": {"github": {}, "mine": {}}}')):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    agent.says(_answer(200_000))
    usage = (await client.get(URL)).json()
    parts = {c["name"]: c for c in usage["components"]}
    names = {name: [b["name"] for b in part.get("breakdown", [])] for name, part in parts.items()}
    assert names == {"Messages": [], "MCP tools": ["github", "mine"], "Memory files": ["~/.claude/CLAUDE.md", "CLAUDE.md"],
                     "Custom Agents": ["writer", "tester"], "System overhead": []}
    assert parts["MCP tools"]["tokens"] == MCP_SERVER_ESTIMATES["github"] + MCP_DEFAULT_ESTIMATE
    assert parts["System overhead"]["tokens"] == SYSTEM_OVERHEAD_BASE
    assert parts["Custom Agents"]["tokens"] < 50  # their text comes in only when they are used
    assert sum(c["tokens"] for c in usage["components"]) == usage["total"]  # nothing is left out or counted twice
    assert ["CLAUDE.md is 58 KB" in s["text"] for s in usage["suggestions"]] == [True]


@pytest.mark.anyio
@pytest.mark.parametrize("config", ["{", "[]", '{"mcpServers": null}', '{"mcpServers": ["github"]}'])
async def test_a_broken_mcp_file(client, agent, config):
    (agent.path / ".mcp.json").write_text(config)
    agent.says(_answer(20_000))
    answer = await client.get(URL)
    assert answer.status_code == 200 and answer.json()["total"] == 20_000
