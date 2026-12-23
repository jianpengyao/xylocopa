"""`python -m reconcile`: shows what doesn't fit together, and with --apply it
deletes rows that belong to nothing, and only those."""

import json
import os
import time

import pytest
from sqlalchemy import text

import orphan_cleanup
import reconcile
from models import (Agent, AgentStatus, AssetMark, Message, MessageRole, MessageStatus, Project,
                    StarredSession, Task)


@pytest.fixture()
def world(tmp_path, db_engine, db_session, monkeypatch, launches):
    """The project "app" with an agent, a task and a starred session, all in order."""
    home, projects, configs = (tmp_path / name for name in ("claude", "projects", "configs"))
    for folder in (home / "projects" / "-app", projects / "app", configs):
        folder.mkdir(parents=True)
    for module in (reconcile, orphan_cleanup):
        monkeypatch.setattr(module, "CLAUDE_HOME", str(home))
    monkeypatch.setattr(reconcile, "PROJECTS_DIR", str(projects))
    monkeypatch.setattr(reconcile, "PROJECT_CONFIGS_PATH", str(configs))
    monkeypatch.setattr(orphan_cleanup, "engine", db_engine)
    (configs / "registry.yaml").write_text("projects:\n- name: app\n")
    (home / "projects" / "-app" / "s1.jsonl").write_text("{}\n")
    add(db_session, "app", projects / "app")
    db_session.add(StarredSession(session_id="s1", project="app"))
    db_session.commit()
    return tmp_path


def add(db, name, path):
    """A project with one of everything."""
    db.add(Project(name=name, display_name=name, path=str(path)))
    db.flush()
    db.add(Agent(id=f"{name}-agent", project=name, name="a", status=AgentStatus.STOPPED))
    db.add(Task(id=f"{name}-task", title="t", project_name=name))
    db.flush()
    db.add(Message(id=f"{name}-msg", agent_id=f"{name}-agent", role=MessageRole.USER, content="hi",
                   status=MessageStatus.COMPLETED))
    db.add(AssetMark(project=name, path="a.png", starred=True))
    db.commit()


def rows(db):
    """What is left, as "table: names"."""
    db.expire_all()
    return {
        "projects": {p.name for p in db.query(Project)},
        "agents": {a.id for a in db.query(Agent)},
        "tasks": {t.id for t in db.query(Task)},
        "messages": {m.id for m in db.query(Message)},
        "stars": {s.session_id for s in db.query(StarredSession)},
        "marks": {m.project for m in db.query(AssetMark)},
    }


IN_ORDER = {"projects": {"app"}, "agents": {"app-agent"}, "tasks": {"app-task"}, "messages": {"app-msg"},
            "stars": {"s1"}, "marks": {"app"}}


def test_apply_leaves_what_is_in_order(world, db_session, capsys):
    assert reconcile.main(["--apply"]) == 0
    assert rows(db_session) == IN_ORDER
    report = capsys.readouterr().out
    assert "Orphan DB rows (path missing): 0" in report and "Starred → missing JSONL: 0" in report


def test_a_project_whose_folder_was_deleted_goes_with_all_it_has(world, db_session, capsys):
    add(db_session, "gone", world / "projects" / "gone")
    before = rows(db_session)
    reconcile.main([])
    assert "gone  (" in capsys.readouterr().out
    assert rows(db_session) == before  # it only looked
    reconcile.main(["--apply"])
    assert rows(db_session) == IN_ORDER


def test_a_project_on_a_disk_that_is_not_mounted_stays(world, db_session):
    """Its agents, tasks and messages were deleted."""
    add(db_session, "far", world / "disk" / "far")
    (world / "projects" / "linked").symlink_to(world / "disk" / "linked")
    add(db_session, "linked", world / "projects" / "linked")
    before = rows(db_session)
    reconcile.main(["--apply"])
    assert rows(db_session) == before


def test_rows_that_belong_to_nothing_go(world, db_session, capsys):
    """Such rows are from databases that were older than the foreign keys."""
    db_session.execute(text("PRAGMA foreign_keys=OFF"))
    db_session.add_all([
        Agent(id="lost-agent", project="none", name="a", status=AgentStatus.STOPPED),
        Agent(id="lost-sub", project="app", name="a", status=AgentStatus.STOPPED, is_subagent=True, parent_id="none"),
        Task(id="lost-task", title="t", project_name="none"),
        Message(id="lost-msg", agent_id="none", role=MessageRole.USER, content="hi", status=MessageStatus.COMPLETED),
        StarredSession(session_id="s2", project="none"),
        AssetMark(project="none", path="a.png", starred=True),
    ])
    db_session.commit()
    capsys.readouterr()
    reconcile.main(["--json", "--apply"])
    assert rows(db_session) == IN_ORDER
    applied = json.loads(capsys.readouterr().out)["applied"]
    assert {name for name, count in applied.items() if count == 1} == {
        "messages_bad_agent_deleted", "agents_bad_project_deleted", "tasks_bad_project_deleted",
        "starred_bad_project_deleted", "asset_marks_bad_project_deleted", "dangling_subagents_deleted"}


def test_a_star_goes_with_its_transcript_but_not_all_at_once(world, db_session):
    """No transcript at all means the wrong home folder, not that all were deleted."""
    db_session.add(StarredSession(session_id="deleted", project="app"))
    db_session.commit()
    reconcile.main(["--apply"])
    assert rows(db_session) == IN_ORDER
    os.unlink(world / "claude" / "projects" / "-app" / "s1.jsonl")
    reconcile.main(["--apply"])
    assert rows(db_session) == IN_ORDER


def test_json_can_be_read_by_a_program(world, db_session, capsys):
    """A sentence about the dry run stood behind it."""
    add(db_session, "gone", world / "projects" / "gone")
    capsys.readouterr()
    reconcile.main(["--json"])
    found = json.loads(capsys.readouterr().out)
    assert [p["name"] for p in found["projects"]["orphan_rows"]] == ["gone"] and "applied" not in found
    reconcile.main(["--json", "--apply"])
    assert json.loads(capsys.readouterr().out)["applied"]["orphan_project_rows_deleted"] == 1
    assert rows(db_session) == IN_ORDER


def test_what_the_report_names(world, db_session, capsys, launches):
    projects = world / "projects"
    for folder in ("new", ".hidden", ".trash/old", ".trash/fresh"):
        (projects / folder).mkdir(parents=True)
    long_ago = time.time() - 40 * 86400
    os.utime(projects / ".trash" / "old", (long_ago, long_ago))
    (projects / "dead").symlink_to(world / "nowhere")
    (world / "elsewhere").mkdir()
    add(db_session, "outside", world / "elsewhere")
    (world / "configs" / "registry.yaml").write_text("projects:\n- name: app\n- name: forgotten\n")
    for session in ("td-app-agen", "td-00000000", "mine"):  # of an agent, of none, the user's own
        launches._create(session, str(world), "claude")

    capsys.readouterr()
    reconcile.main([])
    out = capsys.readouterr().out
    for line in ("External DB rows (outside PROJECTS_DIR): 1\n    - outside",
                 "Unregistered fs dirs: 1\n    - new",
                 f"Dead symlinks: 1\n    - {projects}/dead",
                 "yaml entries missing from DB: 1\n    - forgotten",
                 "DB active rows missing from yaml: 1\n    - outside",
                 "Stale managed tmux sessions: 1\n    - td-00000000",
                 "Trash entries older than 30d: 1\n    - old  (40.0d)"):
        assert line in out
    reconcile.main(["--trash-days", "50"])
    assert "Trash entries older than 50d: 0" in capsys.readouterr().out
    assert {"td-00000000", "mine"} <= set(launches.sessions())
