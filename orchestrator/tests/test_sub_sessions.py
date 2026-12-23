"""Sessions that an agent's session started: found next to its transcript, and
counted with what they cost."""

import json

import pytest

from cc_session_writer import detect_and_record_subsessions, mark_session_ended, upsert_cc_session
from context.pricing import compute_cost
from models import Agent, CCSession, Project

AGENT = "aaaa11112222"
SPLIT = ("total_cache_creation_tokens", "total_cache_creation_5m_tokens", "total_cache_creation_1h_tokens")


def _write(path, *entries):
    with open(path, "w") as f:
        for n, (role, uuid, parent, usage) in enumerate(entries):
            f.write(json.dumps({
                "type": role, "uuid": uuid, "parentUuid": parent, "timestamp": f"2026-01-01T00:00:{n:02}Z",
                "message": {"id": uuid, "role": role, "model": "claude-opus-5", "content": "x", "usage": usage}}) + "\n")


@pytest.fixture()
def folder(db_session, tmp_path):
    """The session "parent" of an agent, and next to it one it started and one it didn't."""
    db_session.add(Project(name="app", display_name="App", path="/srv/app"))
    db_session.flush()
    db_session.add(Agent(id=AGENT, project="app", name="a"))
    db_session.commit()
    upsert_cc_session("parent", AGENT, "/srv/app")
    _write(tmp_path / "parent.jsonl", ("user", "p1", None, None), ("assistant", "p2", "p1", {"output_tokens": 1}))
    _write(tmp_path / "sub.jsonl", ("user", "s1", "p2", None), ("assistant", "s2", "s1", {
        "input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 50,
        "cache_creation": {"ephemeral_5m_input_tokens": 8, "ephemeral_1h_input_tokens": 42}}))
    _write(tmp_path / "users.jsonl", ("user", "u1", None, None))
    _write(tmp_path / "lost.jsonl", ("user", "l1", "of-another", None))
    (tmp_path / "broken.jsonl").write_text("{\n")
    return tmp_path


def _detect(folder, name="parent"):
    return detect_and_record_subsessions(str(folder / f"{name}.jsonl"), "parent", AGENT, project_path="/srv/app", worktree="fix")


def test_a_session_that_the_agents_session_started(db_session, folder):
    assert [_detect(folder), _detect(folder)] == [1, 0]
    assert {s.session_id for s in db_session.query(CCSession)} == {"parent", "sub"}
    sub = db_session.get(CCSession, "sub")
    assert (sub.agent_id, sub.parent_session_id, sub.parent_jsonl_uuid, sub.is_subagent_session) == (AGENT, "parent", "p2", True)
    assert (sub.worktree, sub.end_reason, sub.model, sub.turn_count) == ("fix", "subagent_done", "claude-opus-5", 1)
    assert (sub.ended_at - sub.started_at).total_seconds() == 1
    assert (sub.total_input_tokens, sub.total_output_tokens, sub.total_cache_read_tokens) == (10, 20, 30)
    # The cost is made of the last two. They were missing, and what it wrote to the cache was free.
    assert [getattr(sub, column) for column in SPLIT] == [50, 8, 42]


@pytest.mark.anyio
async def test_what_it_costs(client, folder):
    _detect(folder)
    parent, = (await client.get(f"/api/agents/{AGENT}/cc-sessions")).json()["sessions"]
    sub, = parent["sub_sessions"]
    assert sub["cost_usd"] == pytest.approx(compute_cost({
        "input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 30,
        "cache_creation_5m_tokens": 8, "cache_creation_1h_tokens": 42}, "claude-opus-5"), abs=1e-6)


@pytest.mark.parametrize("name", ["none", "broken"])
def test_a_transcript_that_can_not_be_read(db_session, folder, name):
    assert _detect(folder, name) == 0
    assert db_session.query(CCSession).count() == 1


def test_the_end_of_a_session(db_session, folder):
    totals = {"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 7, "cache_read_input_tokens": 3,
              "cache_creation_5m_tokens": 3, "cache_creation_1h_tokens": 4, "turn_count": 5}
    assert mark_session_ended("parent", "compact", totals)
    row = db_session.get(CCSession, "parent")
    assert row.ended_at and (row.end_reason, row.turn_count) == ("compact", 5)
    assert [getattr(row, column) for column in SPLIT] == [7, 3, 4]
