"""The clean-up deletes only what belonged to a deleted agent.

It used to compare every file name with agents.session_id. Records of subagents never
match one, so all of them counted as leftovers, and with an empty database everything did.
"""

import json
import os
import subprocess
import sys

import pytest

import orphan_cleanup
from models import Agent, AgentMode, AgentStatus, CCSession, Project


@pytest.fixture()
def world(tmp_path, db_engine, db_session, monkeypatch):
    """Sessions 'one' and 'two' belong to agents, 'before' is 'one' before a /clear."""
    monkeypatch.setattr(orphan_cleanup, "engine", db_engine)
    monkeypatch.setattr(orphan_cleanup, "CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setattr(orphan_cleanup, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(orphan_cleanup.tempfile, "gettempdir", lambda: str(tmp_path / "logs"))
    folder = tmp_path / "claude" / "projects" / "-home-me-demo"
    folder.mkdir(parents=True)
    (tmp_path / "demo").mkdir()

    db_session.add(Project(name="demo", display_name="demo", path=str(tmp_path / "demo")))
    db_session.flush()
    for agent, session in (("agent-one", "one"), ("agent-two", "two")):
        db_session.add(Agent(id=agent, project="demo", name=agent, mode=AgentMode.AUTO,
                             status=AgentStatus.STOPPED, session_id=session))
    db_session.flush()
    db_session.add(CCSession(session_id="before", agent_id="agent-one", project_path=str(tmp_path / "demo")))
    db_session.commit()
    for session in ("one", "two", "before"):
        write(folder, session, owner=None)
    return folder


def write(folder, session, owner):
    (folder / f"{session}.jsonl").write_text("{}\n")
    below = folder / session / "subagents" / "workflows" / "wf_1"
    below.mkdir(parents=True)
    (below.parent.parent / "agent-a1.jsonl").write_text("{}\n")
    (below / "agent-b2.jsonl").write_text("{}\n")
    if owner:
        (folder / f"{session}.owner").write_text(json.dumps({"agent_id": owner}))


def found(folder):
    return sorted(os.path.relpath(f["path"], folder) for f in orphan_cleanup.scan_orphans()["orphan_sessions"])


def test_subagents_of_living_agents_stay(world):
    assert found(world) == []


def test_session_of_a_deleted_agent_goes_with_its_subagents(world):
    write(world, "gone", owner="agent-deleted")
    assert found(world) == [
        "gone.jsonl", "gone/subagents/agent-a1.jsonl", "gone/subagents/workflows/wf_1/agent-b2.jsonl",
    ]

    result = orphan_cleanup.delete_orphans(orphan_cleanup.scan_orphans())
    assert result["deleted_sessions"] == 3
    assert not (world / "gone.jsonl").exists()
    for session in ("one", "two", "before"):
        assert (world / f"{session}.jsonl").exists()
        assert (world / session / "subagents" / "agent-a1.jsonl").exists()


def test_a_session_nobody_claims_is_the_users_own(world):
    write(world, "from-a-terminal", owner=None)
    assert found(world) == []


def test_a_session_that_just_started_stays(world):
    """The owner file is written before the database knows the session."""
    write(world, "starting", owner="agent-one")
    assert found(world) == []


@pytest.mark.parametrize("left_over", ["empty", "one agent of its own"])
def test_a_database_that_knows_none_of_the_agents_deletes_nothing(world, db_session, left_over):
    for session, agent in (("x", "agent-x"), ("y", "agent-y"), ("z", "agent-z")):
        write(world, session, owner=agent)
    db_session.query(CCSession).delete()
    db_session.query(Agent).filter(Agent.id != ("agent-one" if left_over != "empty" else "")).delete()
    db_session.commit()
    assert found(world) == []


def test_cache_of_a_deleted_session_goes(world, tmp_path):
    write(world, "gone", owner="agent-deleted")
    cache = tmp_path / "cache" / "-home-me-demo"
    (cache / "gone").mkdir(parents=True)
    for name in ("gone.jsonl", "one.jsonl"):
        (cache / name).write_text("{}\n")
    orphan_cleanup.delete_orphans(orphan_cleanup.scan_orphans())
    assert sorted(os.listdir(cache)) == ["one.jsonl"]


def test_project_on_a_disk_that_is_not_mounted_stays(world, db_session, tmp_path):
    (tmp_path / "linked").symlink_to(tmp_path / "missing-disk" / "linked")
    for name, path in {
        "deleted": tmp_path / "deleted",
        "linked": tmp_path / "linked",
        "on-a-disk": tmp_path / "missing-disk" / "on-a-disk",
    }.items():
        db_session.add(Project(name=name, display_name=name, path=str(path)))
    db_session.commit()
    assert [p["name"] for p in orphan_cleanup.scan_orphans()["orphan_projects"]] == ["deleted"]


def test_script_without_a_database_creates_none(tmp_path):
    script = os.path.join(os.path.dirname(__file__), "..", "..", "cleanup_orphans.py")
    env = {**os.environ, "DB_PATH": str(tmp_path / "none.db"), "HOME": str(tmp_path)}
    run = subprocess.run([sys.executable, script], env=env, capture_output=True, text=True, timeout=60)
    assert run.returncode == 1 and "Database not found" in run.stderr
    assert not (tmp_path / "none.db").exists()
