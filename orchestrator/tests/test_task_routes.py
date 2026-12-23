"""The routes of the tasks page: the lists and counts it shows, what can be
changed, and the agent that sorts the inbox."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from models import Agent, AgentStatus, Message, MessageRole, Project, Task, TaskStatus
from tests.background import until


@pytest.fixture()
def add(db_session, tmp_path):
    """Add a task of the project "app", or change one."""
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path), description="Tables"))
    db_session.commit()

    def task(task_id, **fields):
        db_session.merge(Task(id=task_id, **{"title": f"Task {task_id}", "project_name": "app", **fields}))
        db_session.commit()

    return task


@pytest.fixture()
def no_dispatcher(monkeypatch):
    monkeypatch.setattr("main.app.state.agent_dispatcher", None, raising=False)


def at(now, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat(now).astimezone(tz)

    monkeypatch.setattr("routers.tasks.datetime", Clock)
    monkeypatch.setattr("routers.projects.datetime", Clock)


# ---- Lists and counts ----

@pytest.mark.anyio
@pytest.mark.parametrize("query, found", [
    ("", {"i", "p", "e", "c"}),
    ("status=INBOX", {"i"}),
    ("statuses=INBOX, PENDING,", {"i", "p"}),
    ("statuses=,", {"i", "p", "e", "c"}),
    ("statuses=COMPLETE&status=INBOX", {"c"}),
    ("project=other&status=COMPLETE", {"c"}),
    ("project=nobody", set()),
    ("limit=1", {"c"}),
    ("status=DONE", 400), ("statuses=INBOX,DONE", 400), ("limit=0", 422),
])
async def test_the_filters_of_the_list(client, db_session, add, query, found):
    db_session.add(Project(name="other", display_name="Other", path="/nowhere"))
    db_session.commit()
    for day, (key, status) in enumerate({"i": "INBOX", "p": "PENDING", "e": "EXECUTING", "c": "COMPLETE"}.items()):
        add(key, status=TaskStatus[status], created_at=datetime(2026, 12, 1 + day),
            project_name="other" if key == "c" else "app")
    answer = await client.get(f"/api/v2/tasks?{query}")
    assert answer.status_code == (found if isinstance(found, int) else 200)
    if answer.status_code == 200:
        assert {task["id"] for task in answer.json()} == found


@pytest.mark.anyio
async def test_a_running_task_shows_what_its_agent_says(client, db_session, add):
    add("t1")
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", task_id="t1", last_message_preview="x" * 300))
    db_session.flush()
    db_session.add(Message(agent_id="aaaa11112222", role=MessageRole.USER, content="Fix it"))
    db_session.commit()
    started = datetime.now(timezone.utc) - timedelta(minutes=5)
    add("t1", status=TaskStatus.EXECUTING, agent_id="aaaa11112222", started_at=started)
    [task] = (await client.get("/api/v2/tasks")).json()
    assert task["last_agent_message"] == "x" * 200
    assert 300 <= task["elapsed_seconds"] < 400

    detail = (await client.get("/api/v2/tasks/t1")).json()
    assert [m["content"] for m in detail["conversation"]] == ["Fix it"]
    assert [a["agent_id"] for a in detail["attempt_agents"]] == ["aaaa11112222"]


@pytest.mark.anyio
async def test_the_queue(client, db_session, add):
    now = datetime.now(timezone.utc)
    add("waits", status=TaskStatus.PENDING)
    add("runs", status=TaskStatus.EXECUTING)
    add("done", status=TaskStatus.COMPLETE, completed_at=now)
    add("old", status=TaskStatus.COMPLETE, completed_at=now - timedelta(days=2))
    for key, status, fields in [("a1", "EXECUTING", {"task_id": "runs"}), ("a2", "IDLE", {}), ("a3", "STOPPED", {}),
                                ("a4", "IDLE", {"is_subagent": True, "parent_id": "a2"})]:
        db_session.add(Agent(id=key, project="app", name=key, status=AgentStatus[status], **fields))
        db_session.flush()
    db_session.commit()
    queue = (await client.get("/api/v2/tasks/queue")).json()
    assert [(a["agent_id"], a["status"], a.get("task_title")) for a in queue["agents"]] == [
        ("a1", "EXECUTING", "Task runs"), ("a2", "IDLE", None)]
    assert [t["id"] for t in queue["pending"]] == ["waits"]
    assert [t["id"] for t in queue["today_done"]] == ["done"]
    assert set(queue["capacity"]) == {"app"}


@pytest.mark.anyio
@pytest.mark.parametrize("offset, done, day", [
    (0, "2026-12-22T11:00", "2026-12-22"),
    (-480, "2026-12-22T11:00", "2026-12-22"),    # UTC+8, 19:00
    (-330, "2026-12-21T18:45", "2026-12-22"),    # India, 0:15
    (-345, "2026-12-21T18:00", "2026-12-21"),    # Nepal, 23:45
    (210, "2026-12-22T03:15", "2026-12-21"),     # Newfoundland, 23:45
    (-480, "2026-12-15T17:00", "2026-12-16"),    # the first of the seven days, 1:00
    (480, "2026-12-15T06:00", None),             # more than a week ago
])
async def test_the_week_is_counted_in_the_time_of_the_user(client, add, monkeypatch, tmp_path, offset, done, day):
    """Half an hour was cut from the time zone, and the week began earlier or later by its hours."""
    at("2026-12-22T12:00+00:00", monkeypatch)
    monkeypatch.setattr("config.PROJECTS_DIR", str(tmp_path))
    (tmp_path / "app").mkdir()
    add("t1", status=TaskStatus.COMPLETE, completed_at=datetime.fromisoformat(done))
    counts = (await client.get(f"/api/v2/tasks/counts?tz_offset={offset}")).json()
    assert len(counts["daily"]) == 7
    assert [d["date"] for d in counts["daily"] if d["total"]] == ([day] if day else [])
    assert counts["weekly_total"] == (1 if day else 0)
    [folder] = (await client.get(f"/api/projects/folders?tz_offset={offset}")).json()
    assert (folder["weekly_total"], folder["weekly_success_pct"]) == ((1, 100) if day else (0, 0))


@pytest.mark.anyio
async def test_retries_lower_the_success_of_a_week(client, add):
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    add("first", status=TaskStatus.COMPLETE, completed_at=now)
    add("third", status=TaskStatus.COMPLETE, completed_at=now, attempt_number=3)
    add("lost", status=TaskStatus.FAILED, completed_at=now)
    add("open", status=TaskStatus.INBOX)
    counts = (await client.get("/api/v2/tasks/counts?project=app")).json()
    wanted = {"INBOX": 1, "DONE": 3, "DONE_COMPLETED": 2, "weekly_total": 3, "weekly_completed": 2, "weekly_failed": 1,
              "weekly_retries": 2, "weekly_first_attempt": 1, "weekly_first_attempt_pct": 50, "weekly_success_pct": 40}
    assert {key: counts[key] for key in wanted} == wanted
    assert (await client.get("/api/v2/tasks/counts?project=other")).json()["weekly_total"] == 0


# ---- Changes ----

@pytest.mark.anyio
@pytest.mark.parametrize("status, change, code", [
    ("INBOX", {"title": "New", "priority": 1, "effort": "high", "sort_order": 3}, 200),
    ("INBOX", {"description": None, "worktree_name": "", "notify_at": None, "deferred_to": None}, 200),
    ("INBOX", {"skip_permissions": False, "use_worktree": False}, 200),
    ("INBOX", {"title": ""}, 422),
    ("EXECUTING", {"note": "Look at the borders"}, 200),
    ("COMPLETE", {"note": None}, 200),
    ("EXECUTING", {"title": "New"}, 400),
    ("COMPLETE", {"note": "x", "description": "y"}, 400),
    ("INBOX", {"status": "PENDING"}, 200),
    ("INBOX", {"status": "NOPE"}, 409),
    ("INBOX", {"status": "FAILED"}, 409),
])
async def test_what_can_be_changed(client, db_session, add, status, change, code):
    before = {"description": "Old", "worktree_name": "wt", "note": "n", "deferred_to": datetime(2027, 1, 1),
              "notify_at": datetime(2027, 1, 1)}
    add("t1", status=TaskStatus[status], **before)
    answer = await client.put("/api/v2/tasks/t1", json=change)
    assert answer.status_code == code
    db_session.expire_all()
    task = db_session.get(Task, "t1")
    if code == 200:
        known = {key: value or None for key, value in change.items() if key in answer.json()}
        assert {key: answer.json()[key] or None for key in known} == known
    else:
        assert (task.title, task.status.value, {key: getattr(task, key) for key in before}) == ("Task t1", status, before)


@pytest.mark.anyio
async def test_a_task_cannot_go_to_a_project_that_does_not_exist(client, db_session, add):
    add("t1")
    answer = await client.put("/api/v2/tasks/t1", json={"project_name": "nobody"})
    assert answer.status_code == 400
    answer = await client.post("/api/v2/tasks", json={"title": "New", "project_name": "nobody"})
    assert answer.status_code == 400
    db_session.expire_all()
    assert [task.project_name for task in db_session.query(Task)] == ["app"]


@pytest.mark.anyio
async def test_a_new_order(client, db_session, add):
    for key in "abc":
        add(key)
    answer = await client.put("/api/v2/tasks/reorder", json={"task_ids": ["c", "gone", "a", "b"]})
    assert answer.status_code == 200
    db_session.expire_all()
    assert [t.id for t in db_session.query(Task).order_by(Task.sort_order)] == ["c", "a", "b"]
    assert (await client.put("/api/v2/tasks/reorder", json={"task_ids": []})).status_code == 400


# ---- Agents ----

@pytest.mark.anyio
@pytest.mark.parametrize("verb, code, end", [
    ("dispatch", 400, "INBOX"), ("cancel", 200, "CANCELLED"), ("complete", 200, "COMPLETE"),
])
async def test_a_task_without_a_project(client, db_session, add, no_dispatcher, verb, code, end):
    add("t1", project_name=None)
    assert (await client.post(f"/api/v2/tasks/t1/{verb}")).status_code == code
    db_session.expire_all()
    task = db_session.get(Task, "t1")
    assert (task.status.value, task.completed_at is not None) == (end, end != "INBOX")
    # What is over stays as it is
    assert end == "INBOX" or (await client.post(f"/api/v2/tasks/t1/{verb}")).status_code == 409


@pytest.mark.anyio
@pytest.mark.parametrize("chosen, sorted_in", [(["a", "later", "runs"], {"a"}), (None, {"a", "b", "since"})])
async def test_an_agent_sorts_the_inbox(client, db_session, add, launches, no_dispatcher, chosen, sorted_in):
    """It gets the tasks of the inbox that are due, with the settings it has to keep, and the projects.
    One task with a date made it fail."""
    now = datetime.now(timezone.utc)
    add("a", description="Fix \"it\"", effort="high", skip_permissions=False)
    add("b", project_name=None)
    add("since", deferred_to=now - timedelta(hours=1))
    add("later", deferred_to=now + timedelta(hours=1))
    add("runs", status=TaskStatus.EXECUTING)
    answer = await client.post("/api/v2/tasks/batch-process", json={"task_ids": chosen} if chosen else None)
    assert answer.status_code == 200
    agent = db_session.get(Agent, answer.json()["agent_id"])
    assert (agent.project, agent.task_id) == (".xylo-internal", None)
    assert f"xy-{agent.id[:8]}" in launches.sessions()
    prompt = db_session.query(Message).filter(Message.agent_id == agent.id).one().content
    tasks = json.loads(prompt.split("INBOX TASKS:\n")[1].split("\n\nTOOLS TO USE")[0])
    assert {task["id"] for task in tasks} == sorted_in
    [first] = [task for task in tasks if task["id"] == "a"]
    assert (first["description"], first["project_name"]) == ("Fix \"it\"", "app")
    assert (first["config"]["effort"], first["config"]["skip_permissions"]) == ("high", False)
    projects = json.loads(prompt.split("AVAILABLE PROJECTS:\n")[1].split("\n\nINBOX TASKS")[0])
    assert projects == [{"name": "app", "display_name": "App", "description": "Tables"}]


@pytest.mark.anyio
async def test_there_is_nothing_to_sort(client, db_session, add, launches):
    add("later", deferred_to=datetime.now(timezone.utc) + timedelta(hours=1))
    assert (await client.post("/api/v2/tasks/batch-process")).status_code == 400
    assert launches.sessions() == [] and db_session.query(Agent).count() == 0


@pytest.mark.anyio
async def test_the_summary_of_the_last_attempt_is_written_again(client, db_session, add, monkeypatch):
    asked = []
    monkeypatch.setattr("routers.projects._generate_retry_summary_background", lambda *args: asked.append(args))
    add("t1", attempt_number=1)
    again = "/api/v2/tasks/t1/regenerate-summary"
    assert (await client.post(again)).status_code == 409  # there was no attempt before
    add("t1", attempt_number=3, retry_context="Look at the borders", agent_summary="Old")
    assert (await client.post(again)).status_code == 404
    for day, (key, status) in enumerate({"a1": "STOPPED", "a2": "ERROR", "a3": "EXECUTING"}.items()):
        db_session.add(Agent(id=key, project="app", name=key, status=AgentStatus[status], task_id="t1",
                             created_at=datetime(2026, 12, 1 + day)))
    db_session.commit()
    answer = await client.post(again)
    assert (answer.status_code, answer.json()["agent_summary"]) == (200, ":::generating:::")
    await until(lambda: asked)
    [(agent, task, _title, project, _path, context)] = asked
    assert (agent, task, project, context) == ("a2", "t1", "app", "Look at the borders")


@pytest.mark.anyio
@pytest.mark.parametrize("prompt, name", [("", "task"), ("   ", "task"), (None, "task"), ("Fix the login page!", None)])
async def test_a_name_for_a_worktree(client, prompt, name):
    given = (await client.post("/api/worktree-name", json={"prompt": prompt})).json()["name"]
    assert given == name or name is None and given.replace("-", "").isalnum() and given == given.lower()
