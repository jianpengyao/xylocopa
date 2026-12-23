"""What the project list and the page of a project show and do: folders with their numbers,
sessions and stars, archive and trash, the file browser and the search in old insights."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import routers.projects as rp
from agent_dispatcher import query_insights
from models import (
    Agent, AgentStatus, Message, MessageRole, ProgressInsight, Project, StarredSession, Task, TaskStatus,
)
from tests.test_project_lifecycle import home, register  # noqa: F401 (fixtures)

NOW = datetime.now(timezone.utc).replace(tzinfo=None)


def agent(db, agent_id, status=AgentStatus.STOPPED, project="app", said=None, **fields):
    db.add(Agent(id=agent_id, project=project, name=agent_id, status=status, **fields))
    db.flush()
    for text in said or ():
        db.add(Message(agent_id=agent_id, role=MessageRole.USER, content=text))
    db.commit()


async def get(client, path, **params):
    answer = await client.get(f"/api/projects{path}", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


# ---- The list of folders ----

@pytest.mark.anyio
async def test_folders_with_their_numbers(client, home, register, db_session):
    register("app")
    register("old")
    db_session.get(Project, "old").archived = True
    for name in ("found", ".hidden"):
        (home / "projects" / name).mkdir()
    (home / "projects" / "file.txt").write_text("")
    for task_id, status, days, tries in (
        ("t1", TaskStatus.COMPLETE, 0, 1), ("t2", TaskStatus.FAILED, 0, 1),   # today 1 of 2
        ("t3", TaskStatus.COMPLETE, 2, 3),                                    # 1 of 3 tries
        ("t4", TaskStatus.COMPLETE, 9, 1),                                    # not in this week
        ("t5", TaskStatus.INBOX, None, 1),
    ):
        db_session.add(Task(id=task_id, title=task_id, project_name="app", status=status, attempt_number=tries,
                            completed_at=None if days is None else NOW - timedelta(days=days)))
    db_session.commit()
    agent(db_session, "a1", AgentStatus.IDLE, task_id="t1", last_message_at=NOW)
    agent(db_session, "a2", AgentStatus.EXECUTING, task_id="t2")
    agent(db_session, "a3", AgentStatus.STARTING)
    agent(db_session, "a4", AgentStatus.EXECUTING, is_subagent=True)
    agent(db_session, "b1", project="old")

    folders = {f["name"]: f for f in await get(client, "/folders")}
    assert {name: (f["active"], f["agent_count"]) for name, f in folders.items()} == {
        "app": (True, 3), "found": (False, 0), "old": (False, 1)}
    app = folders["app"]
    assert {key: app[key] for key in app if key.endswith(("_count", "_active", "_total", "_completed", "_pct"))} == {
        "agent_count": 3, "agent_active": 3, "executing_count": 1, "idle_count": 1, "inbox_count": 1,
        "task_total": 2, "task_completed": 1,
        "weekly_total": 3, "weekly_completed": 2, "weekly_success_pct": 42,  # of 50 % and 33 %
    }
    assert app["last_activity"].startswith(NOW.isoformat()[:19])


@pytest.mark.anyio
async def test_projects_with_their_numbers(client, home, register, db_session):
    register("app")
    register("empty")
    for number, (status, task) in enumerate([
        (AgentStatus.STOPPED, TaskStatus.COMPLETE), (AgentStatus.ERROR, TaskStatus.FAILED),
        (AgentStatus.STOPPED, TaskStatus.TIMEOUT), (AgentStatus.STARTING, TaskStatus.PENDING),
        (AgentStatus.EXECUTING, TaskStatus.EXECUTING), (AgentStatus.IDLE, None),
    ]):
        if task:
            db_session.add(Task(id=f"t{number}", title="t", project_name="app", status=task))
            db_session.flush()
        agent(db_session, f"a{number}", status, task_id=task and f"t{number}")
    agent(db_session, "sub", AgentStatus.IDLE, task_id="t0", is_subagent=True, last_message_at=NOW)
    app, empty = await get(client, "")
    numbers = ("agent_total", "agent_active", "task_total", "task_completed", "task_failed", "task_running")
    assert [app[n] for n in numbers] == [6, 3, 5, 1, 2, 2] and app["last_activity"] is None
    assert [empty[n] for n in numbers] == [0] * 6


@pytest.mark.anyio
async def test_agents_of_a_project(client, home, register, db_session):
    register("app")
    register("other")
    agent(db_session, "a1", last_message_at=NOW - timedelta(hours=2))
    agent(db_session, "a2", AgentStatus.IDLE, last_message_at=NOW)
    agent(db_session, "a3", created_at=NOW)  # nothing said yet
    agent(db_session, "a4", is_subagent=True, last_message_at=NOW - timedelta(hours=1))
    agent(db_session, "b1", project="other")
    for params, wanted in (
        ({}, ["a2", "a1", "a3"]), ({"limit": 1}, ["a2"]), ({"status": "STOPPED"}, ["a1", "a3"]),
        ({"include_subagents": True}, ["a2", "a4", "a1", "a3"]),
    ):
        assert [a["id"] for a in await get(client, "/app/agents", **params)] == wanted, params


# ---- Sessions and their stars ----

@pytest.fixture()
def history(home, monkeypatch):
    """Claude Code's list of what the user has typed, in all projects."""
    path = home / "history.jsonl"
    monkeypatch.setattr("config.CLAUDE_HISTORY_PATH", str(path))

    def write(*entries):
        path.write_text("".join((e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)) + "\n" for e in entries))

    return write


def typed(session, text, at, project):
    return {"sessionId": session, "display": text, "timestamp": at, "project": str(project)}


@pytest.mark.anyio
async def test_sessions_of_a_project(client, history, register, db_session):
    app = register("app")
    now = int(time.time() * 1000)
    history(
        typed("s1", "second", now - 1000, app), typed("s1", "first\u2028line", now - 9000, app),
        typed("s2", "in a terminal", now - 5000, f"{app}/"),
        typed("s3", "[Request interrupted by user]", now, app),
        typed("s4", "elsewhere", now, "/somewhere/else"),
        {"display": "no session"}, "", "{broken", "[]", "7",
    )
    agent(db_session, "a1", session_id="s1", said=["first", "second"])
    agent(db_session, "a5", said=["not in the list yet"], created_at=NOW - timedelta(days=1),
          last_message_at=datetime.fromtimestamp(now / 1000 - 3, timezone.utc))
    agent(db_session, "a6")  # nothing was said
    agent(db_session, "a7", is_subagent=True, said=["part of its agent"])

    rows = await get(client, "/app/sessions")
    assert [(r["session_id"], r["first_message"], r["message_count"], r["linked_agent_id"]) for r in rows] == [
        ("s1", "first\u2028line", 2, "a1"), ("a5", "a5", 1, "a5"), ("s2", "in a terminal", 1, None)]
    assert (rows[0]["created_at"], rows[0]["last_activity_at"]) == (now - 9000, now - 1000)


@pytest.mark.anyio
async def test_a_project_elsewhere_in_another_time_zone(client, home, history, register, db_session, monkeypatch):
    """The times of an agent are UTC, wherever the server is."""
    db_session.get(Project, register("app").name).path = str(home / "elsewhere")
    agent(db_session, "a1", said=["hi"], created_at=datetime(2026, 1, 2), last_message_at=datetime(2026, 1, 3))
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        row, = await get(client, "/app/sessions")  # there is no history yet
        history(typed("s1", "in a terminal", 1000, home / "elsewhere"))
        assert [r["session_id"] for r in await get(client, "/app/sessions")] == ["a1", "s1"]
    finally:
        monkeypatch.undo()
        time.tzset()
    day = 24 * 3600 * 1000
    start = int(datetime(2026, 1, 2, tzinfo=timezone.utc).timestamp() * 1000)
    assert (row["created_at"], row["last_activity_at"]) == (start, start + day)
    assert row["project_path"] == str(home / "elsewhere")


@pytest.mark.anyio
async def test_stars(client, history, register, db_session):
    app = register("app")
    history(typed("s1", "first", 1000, app))
    agent(db_session, "a1", said=["first"])
    starred = lambda rows: [r["session_id"] for r in rows if r["starred"]]  # noqa: E731
    url = "/api/projects/app/sessions/{}/star"
    for _ in range(2):  # two devices
        assert (await client.put(url.format("a1"))).json() == {"starred": True}
    assert starred(await get(client, "/app/sessions")) == ["a1"]

    # The agent gets its session after the star: the star moves along.
    db_session.get(Agent, "a1").session_id = "s1"
    db_session.commit()
    assert starred(await get(client, "/app/sessions")) == ["s1"]
    assert [s for s, in db_session.query(StarredSession.session_id)] == ["s1"]
    for _ in range(2):
        assert (await client.delete(url.format("s1"))).json() == {"starred": False}
    assert starred(await get(client, "/app/sessions")) == []


# ---- Archive and trash ----

@pytest.mark.anyio
async def test_archive_and_back(client, home, register, db_session):
    folder = register("app")
    for number, status in enumerate((TaskStatus.INBOX, TaskStatus.PENDING, TaskStatus.COMPLETE)):
        db_session.add(Task(id=f"t{number}", title="t", project_name="app", status=status))
    db_session.commit()
    agent(db_session, "a1", AgentStatus.IDLE, said=["hi"])

    refused = await client.post("/api/projects/app/archive")
    assert refused.status_code == 409 and ": a1. Stop them first." in refused.json()["detail"]
    db_session.get(Agent, "a1").status = AgentStatus.STOPPED
    db_session.commit()
    assert "2 task(s)" in (await client.post("/api/projects/app/archive")).json()["detail"]
    assert (await client.post("/api/projects/app/archive")).status_code == 400
    assert await get(client, "") == []
    db_session.expire_all()
    assert [(t.status, t.project_name) for t in db_session.query(Task).order_by(Task.id)] == [
        (TaskStatus.INBOX, None), (TaskStatus.INBOX, None), (TaskStatus.COMPLETE, "app")]

    # "New project" with its name brings it back with its history.
    assert (await client.post("/api/projects", json={"name": "app", "description": "Again"})).status_code == 201
    assert (await client.post("/api/projects", json={"name": "app"})).status_code == 409
    project, = await get(client, "")
    assert (project["description"], project["agent_total"]) == ("Again", 1)
    assert folder.is_dir()


@pytest.mark.anyio
@pytest.mark.parametrize("known", [True, False])
async def test_a_failed_clone_changes_nothing(client, home, db_session, known, monkeypatch):
    """Neither for a new project nor for one that comes back from the archive."""
    monkeypatch.setenv("LC_ALL", "C")  # git's words
    if known:
        db_session.add(Project(name="app", display_name="App", path=str(home / "projects" / "app"), archived=True,
                               git_remote="https://example.com/app", description="Mine"))
        db_session.commit()
    answer = await client.post("/api/projects", json={
        "name": "app", "git_url": str(home / "no repository"), "description": "Other"})
    assert answer.status_code == 400
    assert "no repository' does not exist" in answer.json()["detail"]
    db_session.expire_all()
    assert [(p.archived, p.git_remote, p.description) for p in db_session.query(Project)] == [
        (True, "https://example.com/app", "Mine")][:known]
    assert os.listdir(home / "projects") == []


@pytest.mark.anyio
async def test_the_internal_project_repairs_itself(client, home, register, db_session):
    """Tidier's own agents run in it. It is set up at every start and never shown."""
    folder = home / "projects" / ".tidier-internal"
    rp.ensure_internal_project(db_session)
    tools = json.loads((folder / ".mcp.json").read_text())
    server, = tools["mcpServers"]["tidier"]["args"]
    assert os.path.isfile(server)

    (folder / "CLAUDE.md").write_text("changed by the user")
    project = db_session.get(Project, ".tidier-internal")
    project.archived, project.path = True, "/moved"
    db_session.commit()
    for broken in ("{", "{}"):
        (folder / ".mcp.json").write_text(broken)
        rp.ensure_internal_project(db_session)
        assert json.loads((folder / ".mcp.json").read_text()) == tools
    db_session.expire_all()
    project, = db_session.query(Project)
    assert (project.archived, project.path) == (False, str(folder))
    assert (folder / "CLAUDE.md").read_text() == "changed by the user"

    register("app")
    assert [p["name"] for p in await get(client, "")] == [p["name"] for p in await get(client, "/folders")] == ["app"]
    assert (await client.post("/api/projects/scan")).json()["scanned"] == 1


@pytest.mark.anyio
async def test_trash(client, home, register):
    register("app", **{"notes.txt": "mine"})
    await client.delete("/api/projects/app")
    trash = home / "projects" / ".trash"
    outside = home / "projects" / "app"
    outside.mkdir()
    assert (await client.post("/api/projects/trash/app/restore")).status_code == 409
    outside.rmdir()
    assert (await client.post("/api/projects/trash/app/restore")).json() == {"status": "restored", "name": "app"}
    assert (outside / "notes.txt").read_text() == "mine"
    assert (outside / "CLAUDE.md").exists() and os.listdir(trash) == []

    (trash / "gone").mkdir()
    (trash / "gone" / "file").write_text("")
    assert (await client.delete("/api/projects/trash/gone")).status_code == 200
    assert (await client.delete("/api/projects/trash/gone")).status_code == 404
    for name in ("..", "%2e%2e", "a%5Cb", "trash", "folders", "%00"):
        for ask in (client.delete(f"/api/projects/trash/{name}"), client.post(f"/api/projects/trash/{name}/restore")):
            assert (await ask).status_code in (400, 404, 405), name
    assert (outside / "notes.txt").exists()


@pytest.mark.anyio
async def test_a_linked_project_can_leave_the_trash(client, home, db_session):
    """Only the link goes, not the folder that the user keeps elsewhere."""
    (home / "elsewhere").mkdir()
    (home / "elsewhere" / "notes.txt").write_text("mine")
    link = home / "projects" / "app"
    link.symlink_to(home / "elsewhere")
    db_session.add(Project(name="app", display_name="App", path=str(link)))
    db_session.commit()
    assert (await client.delete("/api/projects/app")).status_code == 200
    assert await get(client, "/trash") == [{"name": "app"}]
    answer = await client.delete("/api/projects/trash/app")
    assert answer.status_code == 200, answer.text
    assert await get(client, "/trash") == []
    assert (home / "elsewhere" / "notes.txt").read_text() == "mine"


# ---- File browser ----

def names(items):
    return [{item["name"]: names(item["children"])} if item["type"] == "dir" else item["name"] for item in items]


@pytest.mark.anyio
async def test_tree(client, register, monkeypatch):
    app = register("app", **{"a.py": "", ".env": "", ".env.example": "", ".secret": ""})
    for folder in ("src/deep/deeper", "node_modules/x", ".git", "Build", "app.egg-info", "vanishes"):
        (app / folder).mkdir(parents=True)
    (app / "src" / "deep" / "deeper" / "too far.py").write_text("")
    (app / "src" / "b.py").write_text("")
    real = os.listdir

    def listdir(path="."):
        if str(path).endswith("vanishes"):  # an agent cleans up at this moment
            os.rmdir(path)
        return real(path)

    monkeypatch.setattr(os, "listdir", listdir)
    data = await get(client, "/app/tree")
    assert data["root"] == str(app)
    assert names(data["tree"]) == [".env", ".env.example", "a.py", {"src": ["b.py", {"deep": [{"deeper": []}]}]},
                                   {"vanishes": []}]
    assert names((await get(client, "/app/tree", depth=1))["tree"])[-1] == {"src": []}


@pytest.mark.anyio
@pytest.mark.parametrize("path, status, content", [
    ("a.py", 200, "x = 1\n"), ("sub/../a.py", 200, "x = 1\n"), ("bytes.bin", 200, "\ufffd!"),
    ("none.py", 404, None), ("sub", 404, None),
    ("../secret", 400, None), ("../app-2/secret", 400, None), ("/etc/hostname", 400, None),
])
async def test_browse(client, register, path, status, content):
    app = register("app", **{"a.py": "x = 1\n"})
    register("app-2", secret="mine")
    (app / "sub").mkdir()
    (app / "bytes.bin").write_bytes(b"\xff!")
    (app.parent / "secret").write_text("mine")
    answer = await client.get("/api/projects/app/browse", params={"path": path})
    assert (answer.status_code, answer.json().get("content")) == (status, content)


@pytest.mark.anyio
async def test_limits_of_the_search(client, register, monkeypatch):
    app = register("app", **{f"needle{n}.txt": "needle\n" * 5 for n in range(4)})
    (app / "long.txt").write_text("a" * 500 + "needle" + "b" * 500)
    (app / "needle.bin").write_text("needle")  # found by its name only
    (app / ".env").write_text("needle")
    for folder in ("node_modules", ".git"):
        (app / folder).mkdir()
        (app / folder / "needle.txt").write_text("needle")
    found = await get(client, "/app/search-files", q="NEEDLE")
    assert sorted(found["name_matches"]) == ["needle.bin"] + [f"needle{n}.txt" for n in range(4)]
    lines = {match["path"]: match["matches"] for match in found["content_matches"]}
    assert sorted(lines) == [".env", "long.txt"] + [f"needle{n}.txt" for n in range(4)]
    assert [line["line"] for line in lines["needle0.txt"]] == [1, 2, 3]
    assert lines["long.txt"] == [{"line": 1, "text": f"...{'a' * 80}needle{'b' * 160}..."}]
    assert (found["total_files"], found["truncated"]) == (11, False)

    few = await get(client, "/app/search-files", q="needle", limit=2)
    assert (len(few["name_matches"]), len(few["content_matches"])) == (2, 2)
    monkeypatch.setattr(rp, "_SEARCH_TIME_BUDGET_SEC", -1)
    assert (await get(client, "/app/search-files", q="needle"))["truncated"] is True
    assert (await client.get("/api/projects/app/search-files", params={"q": "n"})).status_code == 400


# ---- Settings, hint and insights ----

@pytest.mark.anyio
async def test_settings(client, register, db_session, monkeypatch):
    changed = []
    monkeypatch.setattr("dropbox_sync.engine.on_project_settings_changed", changed.append)
    register("app")
    for sent, kept in (
        ({"emoji": "🐝"}, {"emoji": "🐝"}), ({"emoji": "  "}, {"emoji": None}), ({"emoji": "x" * 20}, {"emoji": "x" * 16}),
        ({"ai_insights": 1}, {"ai_insights": True, "emoji": "x" * 16}),
        ({"dropbox_folders": ["b", "a", "b"]}, {"dropbox_folders": '["a", "b"]'}),
        ({"dropbox_ignore": "*.log"}, {"dropbox_ignore": "*.log"}), ({"dropbox_ignore": " "}, {"dropbox_ignore": None}),
    ):
        answer = (await client.patch("/api/projects/app/settings", json=sent)).json()
        assert {key: answer[key] for key in kept} == kept
    assert changed == ["app"] * 3
    for bad in (["../x"], [".."], [""], ["a\\b"], "a", [1]):
        answer = await client.patch("/api/projects/app/settings", json={"emoji": "no", "dropbox_folders": bad})
        assert answer.status_code == 400
    assert (await client.patch("/api/projects/app/settings", json={"dropbox_ignore": 5})).status_code == 400
    db_session.expire_all()
    project = db_session.get(Project, "app")
    assert (project.emoji, project.dropbox_folders) == ("x" * 16, '["a", "b"]')


@pytest.fixture()
def openai(monkeypatch):
    """OpenAI's client, which answers with `says`."""
    asked = SimpleNamespace(says='{"emoji": "🔧", "hint": "fixed the tables"}', prompts=[])

    async def create(messages, **options):
        asked.prompts.append(messages[-1]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=asked.says))])

    completions = SimpleNamespace(completions=SimpleNamespace(create=create))
    monkeypatch.setattr("openai.AsyncOpenAI", lambda **options: SimpleNamespace(chat=completions))
    monkeypatch.setenv("OPENAI_API_KEY", "for this test")
    return asked


@pytest.mark.anyio
async def test_hint_what_the_project_was_about(client, home, register, db_session, openai):
    register("app")
    agent(db_session, "a1", said=["Fix   the\ntables", "x" * 500])
    agent(db_session, "a2", said=["part of another"], is_subagent=True)
    agent(db_session, "a3")
    agent(db_session, "a4", said=["sort the tasks"])
    db_session.get(Agent, "a4").name = "You are the triage agent"
    db_session.commit()

    for silent in ("a2", "a3", "a4", "none"):
        await rp._refresh_resume_hint(silent)
    assert openai.prompts == []

    async def shown():
        folder, = await get(client, "/folders")
        return folder["resume_emoji"], folder["resume_hint"]

    await rp._refresh_resume_hint("a1")
    prompt, = openai.prompts
    assert "user: Fix the tables\n" in prompt and "x" * 400 + "…" in prompt and "x" * 401 not in prompt
    assert await shown() == ("🔧", "fixed the tables")
    for answer in ("no JSON", '{"emoji": "🎉", "hint": ""}'):  # the last good one stays
        openai.says = answer
        await rp._refresh_resume_hint("a1")
        assert await shown() == ("🔧", "fixed the tables")
    assert len(openai.prompts) == 3


@pytest.fixture()
def index(db_engine):
    """The full-text index that the server creates at its start."""
    import database
    with db_engine.connect() as conn:
        database._migrate_progress_insights(conn)


@pytest.mark.anyio
async def test_insights_follow_the_file(client, home, register, db_session, index):
    app = register("app")
    assert (await client.post("/api/projects/app/rebuild-insights")).status_code == 404
    (app / "PROGRESS.md").write_text(
        "# Notes\n1. not dated\n\n## 2026-01-02 — Daily\n1. Tables need an index\n2. The cache is a file\n"
        "\n## 2026-01-03\n1. Colours come from the theme\n")
    answer = await client.post("/api/projects/app/rebuild-insights")
    assert answer.json() == {"success": True, "purged": 0, "imported": 3}
    assert query_insights(db_session, "app", "tables") == ["[2026-01-02] Tables need an index"]

    await client.put("/api/projects/app/file", json={"path": "PROGRESS.md", "content": "## 2026-01-03\n1. No theme\n"})
    assert query_insights(db_session, "app", "tables") == []
    assert query_insights(db_session, "app", "theme") == ["[2026-01-03] No theme"]


@pytest.mark.anyio
@pytest.mark.parametrize("by", ["delete", "clean-up"])
async def test_insights_of_a_deleted_project_do_not_come_back(client, home, register, db_session, db_engine, index, by, monkeypatch):
    """SQLite gives the numbers of deleted rows to new ones, and the index kept the old text for them."""
    import orphan_cleanup
    monkeypatch.setattr(orphan_cleanup, "engine", db_engine)
    (register("old") / "PROGRESS.md").write_text("## 2026-01-02\n1. Tables need an index\n")
    await client.post("/api/projects/old/rebuild-insights")
    if by == "delete":
        assert (await client.delete("/api/projects/old")).status_code == 200
    else:
        (home / "projects" / "old").rename(home / "taken away")
        assert orphan_cleanup.delete_orphans({"orphan_projects": [{"name": "old"}]})["deleted_projects"] == 1
    db_session.expire_all()
    assert db_session.query(ProgressInsight).count() == 0

    (register("app") / "PROGRESS.md").write_text("## 2026-01-03\n1. Colours come from the theme\n")
    await client.post("/api/projects/app/rebuild-insights")
    assert query_insights(db_session, "app", "tables") == []
    assert query_insights(db_session, "app", "theme") == ["[2026-01-03] Colours come from the theme"]
