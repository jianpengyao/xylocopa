"""CLAUDE.md and PROGRESS.md proposals and insights that Claude writes in the background.

`claude` is a small script here: it notes how it was called, waits as long as there is
a file "wait", and prints the answer of the test.
"""

import subprocess
import threading
from datetime import datetime, timezone

import pytest

import routers.projects as rp
from models import Agent, AgentInsightSuggestion, AgentStatus, Message, MessageRole, ProgressInsight, Project, Task, TaskStatus
from tests.background import until

OLD = "# App\n- one\n- two\n- three\n"
NEW = "# App\n- one\n- 2\n- three\n- four\n"


def file(text):
    """How Claude answers with a file."""
    return f"<new_claude_md>\n{text}</new_claude_md>"


class Claude:
    def __init__(self, folder):
        self.folder = folder
        folder.mkdir()
        self.bin = folder / "claude"
        self.bin.write_text(f"""#!/bin/sh
cd {folder}
echo $$ >> started
printf '%s\\n' "$@" > arguments
cat > prompt
while [ -e wait ]; do sleep 0.01; done
cat answer
exit $(cat code)
""")
        self.bin.chmod(0o755)
        self.says("")

    def says(self, answer, code=0):
        (self.folder / "answer").write_text(answer)
        (self.folder / "code").write_text(str(code))

    def waits(self, on=True):
        (self.folder / "wait").touch() if on else (self.folder / "wait").unlink(missing_ok=True)

    @property
    def runs(self):
        started = self.folder / "started"
        return len(started.read_text().split()) if started.exists() else 0

    @property
    def prompt(self):
        return (self.folder / "prompt").read_text()


@pytest.fixture()
def claude(tmp_path, monkeypatch):
    claude = Claude(tmp_path / "bin")
    monkeypatch.setattr("claude_call.CLAUDE_BIN", str(claude.bin))
    yield claude
    claude.waits(False)
    # The next test must not get the answer of this one: wait until no thread has work left.
    free = threading.Barrier(rp.INSIGHT_EXECUTOR._max_workers)
    for thread in [rp.INSIGHT_EXECUTOR.submit(free.wait, 10) for _ in range(free.parties)]:
        thread.result(10)
    rp._claudemd_job_clear("app")
    rp._progress_job_clear("app")


@pytest.fixture()
def app(tmp_path, db_session, claude):
    folder = tmp_path / "app"
    folder.mkdir()
    (folder / "CLAUDE.md").write_text(OLD)
    db_session.add(Project(name="app", display_name="App", path=str(folder)))
    task = Task(id="t1", title="Tables", project_name="app", status=TaskStatus.COMPLETE)
    db_session.add(task)
    db_session.flush()
    db_session.add(Agent(id="a1", project="app", name="Tables", status=AgentStatus.STOPPED, task_id="t1"))
    db_session.flush()
    task.agent_id = "a1"
    db_session.add(Message(agent_id="a1", role=MessageRole.AGENT, content="I fixed the tables"))
    db_session.commit()
    return folder


async def propose(client, kind="refresh-claudemd"):
    """Ask for a proposal and wait for it."""
    assert (await client.post(f"/api/projects/app/{kind}")).json() == {"status": "started"}
    get_job = rp._claudemd_job_get if kind == "refresh-claudemd" else rp._progress_job_get
    await until(lambda: get_job("app")["status"] != "running")
    return (await client.get(f"/api/projects/app/{kind}/status")).json()


def apply(client, **body):
    return client.post("/api/projects/app/apply-claudemd", json=body)


# ---- CLAUDE.md ----

@pytest.mark.anyio
async def test_a_proposal_from_the_question_to_the_file(client, app, claude):
    (app / "package.json").write_text('{"name": "tables"}')
    assert (await client.get("/api/projects/app/refresh-claudemd/status")).json() == {"status": "none"}
    claude.says(file(NEW))
    claude.waits()
    for status in ("started", "running", "running"):  # a second click starts no second run
        assert (await client.post("/api/projects/app/refresh-claudemd")).json() == {"status": status}
    assert (await client.get("/api/projects/app/refresh-claudemd/status")).json() == {"status": "running"}
    assert (await client.get("/api/projects/claudemd-pending")).json() == {"count": 0, "projects": []}
    assert (await apply(client, mode="accept_all")).status_code == 410
    claude.waits(False)
    await until(lambda: rp._claudemd_job_get("app")["status"] != "running")

    assert claude.runs == 1
    assert all(known in claude.prompt for known in (OLD, "I fixed the tables", '{"name": "tables"}'))
    assert (await client.get("/api/projects/claudemd-pending")).json() == {"count": 1, "projects": ["app"]}
    status = (await client.get("/api/projects/app/refresh-claudemd/status")).json()
    data = status["data"]
    assert (status["status"], data["current"], data["proposed"], data["warning"]) == ("complete", OLD, NEW, None)
    hunk, = data["hunks"]
    changed = [(line["type"], line["content"]) for line in hunk["lines"] if line["type"] != "context"]
    assert changed == [("removed", "- two"), ("added", "- 2"), ("added", "- four")]
    assert (app / "CLAUDE.md").read_text() == OLD

    assert (await apply(client, mode="accept_all")).json() == {"success": True, "content": NEW, "lines": 5}
    assert (app / "CLAUDE.md").read_text() == NEW
    assert (await apply(client, mode="accept_all")).status_code == 410
    assert (await client.get("/api/projects/claudemd-pending")).json()["count"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize("body, text", [
    ({"final_content": "# My choice\n"}, "# My choice\n"),
    ({"final_content": ""}, ""),
    ({"accepted_hunk_ids": []}, OLD),
    ({"accepted_hunk_ids": [0]}, "# App\n- one\n- 2\n- three\n"),
    ({"accepted_hunk_ids": [1]}, OLD + "- four\n"),
])
async def test_only_a_part_of_a_proposal(client, app, claude, body, text):
    claude.says(file(NEW))
    await propose(client)
    assert (await apply(client, mode="all")).status_code == 400
    assert (await apply(client, mode="selective", **body)).json()["content"] == text
    assert (app / "CLAUDE.md").read_text() == text


@pytest.mark.anyio
@pytest.mark.parametrize("answer, proposed", [
    ("Here is the new file:\n\n<new_claude_md>\n# App\n- new\n</new_claude_md>", "# App\n- new\n"),
    ("<new_claude_md># App\n- new</new_claude_md>\nTell me if you want more.", "# App\n- new\n"),
    ("```\n<new_claude_md>\n\n# App\n- new\n</new_claude_md>\n```", "# App\n- new\n"),
])
async def test_small_talk_around_the_file_is_left_out(client, app, claude, answer, proposed):
    claude.says(answer)
    assert (await propose(client))["data"]["proposed"] == proposed


@pytest.mark.anyio
async def test_a_first_and_a_long_claudemd(client, app, claude):
    (app / "CLAUDE.md").unlink()
    claude.says(file("# App\n"))
    data = (await propose(client))["data"]
    assert (data["is_new"], data["proposed"], data["hunks"]) == (True, "# App\n", [])
    assert (await apply(client, mode="accept_all")).status_code == 200
    assert (app / "CLAUDE.md").read_text() == "# App\n"

    claude.says(file("# App\n" + "- rule\n" * 80))
    assert "81 lines" in (await propose(client))["data"]["warning"]


@pytest.mark.anyio
async def test_an_answer_without_changes_can_not_empty_the_file(client, app, claude):
    claude.says(file(OLD))
    assert (await propose(client))["data"] == {"hunks": [], "message": "No changes needed"}
    assert (await apply(client, mode="accept_all")).status_code == 400
    assert (app / "CLAUDE.md").read_text() == OLD


@pytest.mark.anyio
@pytest.mark.parametrize("mode", [{"mode": "accept_all"}, {"mode": "selective", "final_content": "# Mine"}])
async def test_a_change_after_the_question_is_not_replaced(client, app, claude, mode):
    claude.says(file(NEW))
    await propose(client)
    (app / "CLAUDE.md").write_text(OLD + "- written by an agent\n")
    answer = await apply(client, **mode)
    assert answer.status_code == 409 and "has changed" in answer.json()["detail"]
    assert (app / "CLAUDE.md").read_text() == OLD + "- written by an agent\n"
    assert (await propose(client))["status"] == "complete"  # and the user can ask again


@pytest.mark.anyio
async def test_a_long_progress_file(client, app, claude):
    """An argument of a program can have 128 KB at most, and PROGRESS.md only grows."""
    (app / "PROGRESS.md").write_text("- a lesson\n" * 15_000)
    claude.says(file(NEW))
    assert (await propose(client))["status"] == "complete"
    assert claude.prompt.count("- a lesson\n") == 15_000


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["refresh-claudemd", "summarize-progress"])
@pytest.mark.parametrize("answer, code", [("# App", 1), ("", 0), ("```\n```", 0), ("Execution error", 0), ("missing", None), ("no program", None)])
async def test_the_user_hears_that_claude_failed(client, app, claude, kind, answer, code):
    if code is not None:
        claude.says(answer, code)
    elif answer == "missing":
        claude.bin.unlink()
    else:
        claude.bin.write_text("no program")
        claude.bin.chmod(0o644)
    status = await propose(client, kind)
    assert status["status"] == "error" and status["message"]
    if kind == "refresh-claudemd":
        assert (await client.get("/api/projects/claudemd-pending")).json()["count"] == 0
        assert (await apply(client, mode="accept_all")).status_code == 410


@pytest.mark.anyio
@pytest.mark.parametrize("kind, jobs", [("refresh-claudemd", rp._claudemd_jobs), ("summarize-progress", rp._progress_jobs)])
async def test_a_proposal_does_not_stay_for_ever(client, app, claude, kind, jobs):
    claude.says(file(NEW) + "\n1. A lesson")
    url = f"/api/projects/app/{kind}"
    for age, status in ((590, "complete"), (610, "none")):
        await propose(client, kind)
        jobs["app"]["ts"] -= age
        assert (await client.get(f"{url}/status")).json()["status"] == status
    await propose(client, kind)
    assert (await client.delete(url)).json() == {"success": True}
    assert (await client.get(f"{url}/status")).json() == {"status": "none"}

    # A run that never came to an end can be started again after 15 minutes.
    claude.waits()
    assert (await client.post(url)).json() == {"status": "started"}
    for age, status in ((890, "running"), (20, "none")):
        jobs["app"]["ts"] -= age
        assert (await client.get(f"{url}/status")).json() == {"status": status}


# ---- PROGRESS.md ----

LESSONS = "1. The cache key has the size\n2. Tables need an index"
SECTION = f"## {datetime.now(timezone.utc).date()} — Daily Insights\n{LESSONS}"


@pytest.mark.anyio
@pytest.mark.parametrize("before, joined", [
    (None, ""), ("", ""), ("# Notes", "# Notes\n\n"), ("# Notes\n", "# Notes\n\n\n"), ("# Notes\n\n", "# Notes\n\n"),
])
async def test_a_summary_is_added_to_the_file(client, app, claude, db_session, before, joined):
    if before is not None:
        (app / "PROGRESS.md").write_text(before)
    claude.says(f"```markdown\n{LESSONS}\n```")
    assert (await propose(client, "summarize-progress"))["data"] == {"proposed": SECTION, "is_append": True}
    assert "I fixed the tables" in claude.prompt

    assert (await client.post("/api/projects/app/apply-progress")).status_code == 200
    assert (app / "PROGRESS.md").read_text() == f"{joined}{SECTION}\n"
    assert [i.content for i in db_session.query(ProgressInsight)] == ["The cache key has the size", "Tables need an index"]
    # A second click adds nothing.
    assert (await client.post("/api/projects/app/apply-progress")).status_code == 410
    assert (app / "PROGRESS.md").read_text().count("Tables need") == 1


@pytest.mark.anyio
async def test_a_summary_leaves_the_rest_of_the_file_as_it_is(client, app, claude):
    """A letter in an old encoding was replaced by a question mark."""
    (app / "PROGRESS.md").write_bytes(b"caf\xe9\r\n\n")
    claude.says(LESSONS)
    await propose(client, "summarize-progress")
    assert (await client.post("/api/projects/app/apply-progress")).status_code == 200
    assert (app / "PROGRESS.md").read_bytes() == b"caf\xe9\r\n\n" + f"{SECTION}\n".encode()


@pytest.mark.anyio
async def test_a_day_without_sessions(client, app, claude, db_session):
    db_session.query(Message).delete()
    db_session.commit()
    assert (await propose(client, "summarize-progress"))["data"] == {"message": "No agent sessions today"}
    assert (await client.post("/api/projects/app/apply-progress")).status_code == 400
    assert claude.runs == 0 and not (app / "PROGRESS.md").exists()


@pytest.mark.anyio
async def test_a_summary_is_added_once_even_if_the_index_fails(client, app, claude, monkeypatch):
    claude.says(LESSONS)
    await propose(client, "summarize-progress")

    def fail(*args):
        raise OSError("database is locked")

    monkeypatch.setattr("agent_dispatcher.store_insights", fail)
    for _ in range(2):
        try:
            await client.post("/api/projects/app/apply-progress")
        except OSError:
            pass
    assert (app / "PROGRESS.md").read_text().count("Tables need") == 1


# ---- Insights of one agent ----

async def ask_for_insights(client):
    assert (await client.post("/api/agents/a1/regenerate-insights")).json() == {"success": True}


def insight_state(db):
    db.expire_all()
    agent = db.get(Agent, "a1")
    return agent.insight_status, agent.has_pending_suggestions, [s.content for s in db.query(AgentInsightSuggestion)]


@pytest.mark.anyio
@pytest.mark.parametrize("answer, code, state", [
    ("1. First\n2. Second", 0, (None, True, ["First", "Second"])),
    ("```\n1. First\n```", 0, (None, True, ["First"])),
    ("```\n1. First", 0, (None, True, ["First"])),
    ("1. First", 1, ("failed", False, [])),
    ("Execution error", 0, ("failed", False, [])),
    ("Nothing to say", 0, ("failed", False, [])),
    ("NONE", 0, (None, False, [])),
    ("", 0, ("failed", False, [])),
])
async def test_insights_of_an_agent(client, app, claude, db_session, answer, code, state):
    claude.says(answer, code)
    await ask_for_insights(client)
    await until(lambda: insight_state(db_session)[0] != "generating")
    assert insight_state(db_session) == state
    summary = "\n".join(f"{i}. {text}" for i, text in enumerate(state[2], 1)) or None
    assert db_session.get(Task, "t1").agent_summary == summary
    assert "I fixed the tables" in claude.prompt


@pytest.mark.anyio
async def test_insights_without_a_claude(client, app, claude, db_session):
    claude.bin.unlink()
    await ask_for_insights(client)
    await until(lambda: insight_state(db_session) == ("failed", False, []))


@pytest.mark.anyio
async def test_a_cancelled_run_ends_claude_and_leaves_nothing(client, app, claude, db_session):
    """The user goes on with the agent while Claude still writes about it."""
    claude.says("1. First")
    claude.waits()
    await ask_for_insights(client)
    await until(lambda: (rp._INSIGHT_RUNS.get("a1") or {}).get("proc") and claude.runs)
    process = rp._INSIGHT_RUNS["a1"]["proc"]
    assert rp.cancel_insight_run("a1") is True
    await until(lambda: "a1" not in rp._INSIGHT_RUNS)
    assert process.returncode < 0
    assert insight_state(db_session) == ("generating", False, [])  # what "resume" sets is up to it
    assert rp.cancel_insight_run("a1") is False


@pytest.mark.anyio
async def test_a_cancel_when_the_answer_is_already_there(client, app, claude, db_session, monkeypatch):
    claude.says("1. First")
    monkeypatch.setattr(rp, "_parse_insights", lambda answer: rp.cancel_insight_run("a1") and [answer])
    await ask_for_insights(client)
    await until(lambda: claude.runs and "a1" not in rp._INSIGHT_RUNS)
    assert insight_state(db_session) == ("generating", False, [])


@pytest.mark.anyio
async def test_a_new_run_right_after_a_cancelled_one(client, app, claude, db_session):
    claude.says("1. First")
    claude.waits()
    await ask_for_insights(client)
    await until(lambda: claude.runs)
    rp.cancel_insight_run("a1")
    db_session.get(Agent, "a1").insight_status = None  # resumed, and stopped again
    db_session.commit()
    await ask_for_insights(client)
    await until(lambda: claude.runs == 2)
    claude.waits(False)
    await until(lambda: insight_state(db_session) == (None, True, ["First"]))


@pytest.mark.anyio
async def test_insights_that_take_too_long(client, app, claude, db_session, monkeypatch):
    real = subprocess.Popen.communicate
    monkeypatch.setattr(subprocess.Popen, "communicate",
                        lambda self, input=None, timeout=None: real(self, input, timeout and 0.3))
    claude.says("1. First")
    claude.waits()
    await ask_for_insights(client)
    await until(lambda: insight_state(db_session) == ("failed", False, []))


@pytest.mark.anyio
async def test_insights_that_can_not_be_stored(client, app, claude, db_session, monkeypatch):
    """The user can ask again; an agent that is "generating" can not be asked."""
    claude.says("1. First")
    with monkeypatch.context() as patch:
        patch.setattr(rp, "_clip_summary", lambda text: 1 / 0)
        await ask_for_insights(client)
        await until(lambda: "a1" not in rp._INSIGHT_RUNS and claude.runs)
        assert insight_state(db_session) == ("failed", False, [])
    await ask_for_insights(client)
    await until(lambda: insight_state(db_session) == (None, True, ["First"]))


@pytest.mark.anyio
async def test_no_insights_about_an_agent_that_goes_on(client, app, claude, db_session):
    """Many agents were stopped at once, and the user goes on with one that still waits for its turn."""
    busy = threading.Event()
    others = [rp.INSIGHT_EXECUTOR.submit(busy.wait, 10) for _ in range(rp.INSIGHT_EXECUTOR._max_workers)]
    claude.says("1. First")
    try:
        await ask_for_insights(client)
        rp.cancel_insight_run("a1")  # as "resume" does
        agent = db_session.get(Agent, "a1")
        agent.status, agent.insight_status = AgentStatus.IDLE, None
        db_session.commit()
    finally:
        busy.set()
    assert all(other.result(10) for other in others)
    rp.INSIGHT_EXECUTOR.submit(lambda: None).result(10)
    await until(lambda: "a1" not in rp._INSIGHT_RUNS)
    assert claude.runs == 0
    assert insight_state(db_session) == (None, False, [])
