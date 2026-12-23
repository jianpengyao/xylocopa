"""What earlier sessions taught: the summary of a day adds it to PROGRESS.md, and
a new agent gets what fits its work."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import main
import routers.projects
from agent_dispatcher import AgentDispatcher, store_insights
from database import _migrate_progress_insights
from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Project, Task, TaskStatus
from tests.background import until

TODAY = datetime.now(timezone.utc)


@pytest.fixture()
def project(db_session, db_engine, tmp_path, monkeypatch, launches):
    with db_engine.connect() as conn:
        _migrate_progress_insights(conn)  # the search index
    routers.projects._progress_job_clear("app")
    d = AgentDispatcher(MagicMock())
    monkeypatch.setattr(d, "_emit", lambda message: message.close())
    monkeypatch.setattr(main.app.state, "agent_dispatcher", d, raising=False)
    monkeypatch.setattr(main.app.state, "permission_manager", None, raising=False)
    (tmp_path / "app").mkdir()
    project = Project(name="app", display_name="App", path=str(tmp_path / "app"))
    db_session.add(project)
    db_session.add(Project(name="other", display_name="Other", path=str(tmp_path / "other")))
    db_session.commit()
    return project


def _insights(project, days_ago, *texts):
    day = (TODAY - timedelta(days=days_ago)).date().isoformat()
    section = "\n".join(f"{i}. {text}" for i, text in enumerate(texts, 1))
    return store_insights(None, project, day, f"## {day}\n{section}")


@pytest.mark.anyio
async def test_a_new_agent_gets_what_fits_its_task(client, db_session, project, launches):
    assert _insights("app", 90, "The login page needs a CSRF token", "Fonts come from a proxy") == 2
    assert _insights("app", 90, "The login page needs a CSRF token") == 0  # known
    _insights("app", 2, "Tests need a running tmux")
    _insights("other", 2, "The login of the other project is broken")
    db_session.add(Task(id="task1", title="Fix the login pages", project_name="app", status=TaskStatus.INBOX,
                        description='AND it says "OR" NOT found: * ( ^'))
    db_session.commit()

    assert (await client.post("/api/v2/tasks/task1/dispatch")).status_code == 200
    await until(lambda: launches.prompts)
    prompt, = launches.prompts
    assert prompt.index("The login page needs a CSRF token") < prompt.index("Tests need a running tmux")
    assert "Fonts come" not in prompt and "other project" not in prompt


@pytest.mark.anyio
@pytest.mark.parametrize("prompt, found", [
    ("why does the login fail", ["CSRF token"]),
    ("hello", []),
    ("???", []),
])
async def test_a_new_chat_gets_only_what_fits(client, db_session, project, launches, prompt, found):
    _insights("app", 1, "The login page needs a CSRF token", "Tests need a running tmux")
    answer = await client.post("/api/agents", json={"project": "app", "prompt": prompt, "mode": "AUTO"})
    assert answer.status_code == 201, answer.text
    await until(lambda: launches.prompts)
    assert ("past insights" in launches.prompts[0]) == bool(found)
    assert all(text in launches.prompts[0] for text in found)
    assert "running tmux" not in launches.prompts[0]


@pytest.fixture()
def summary(client, db_session, project, tmp_path, monkeypatch):
    """summary(answer) asks for the summary of the day. A Claude writes three
    insights, and is then asked which of those that look known are duplicates."""
    agent = Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.STOPPED)
    db_session.add(agent)
    db_session.flush()
    db_session.add(Message(agent_id=agent.id, role=MessageRole.USER, content="Fix it", status=MessageStatus.COMPLETED))
    db_session.commit()
    (tmp_path / "app" / "PROGRESS.md").write_text(
        "## Before\n1. `login.py` needs a token\n2. `cache.py` never expires\n")

    async def run(answer):
        program = tmp_path / "claude"
        program.write_text(f"""#!/bin/sh
if grep -q "Which of the new ones are duplicates"; then {answer}; else
[ "{answer}" = gone ] && rm "$0"
cat <<'END'
1. `login.py` asks for a token
2. `mail.py` sends twice
3. `cache.py` expires after a day
END
fi
""")
        program.chmod(0o755)
        monkeypatch.setattr("claude_call.CLAUDE_BIN", str(program))
        assert (await client.post("/api/projects/app/summarize-progress")).status_code == 200
        for _ in range(1000):
            status = (await client.get("/api/projects/app/summarize-progress/status")).json()
            if status["status"] != "running":
                return status
            await until(lambda: True)
        raise AssertionError("still running")
    return run


@pytest.mark.anyio
@pytest.mark.parametrize("answer, kept", [
    ("echo NONE", ["login", "mail", "cache"]),
    ("echo 1", ["mail", "cache"]),
    ("echo 1, 3, 99", ["mail"]),
    ("echo 2, 3", ["login", "mail"]),
    ("echo The first one", ["login", "mail", "cache"]),
    ("true", ["login", "mail", "cache"]),
    ("exit 1", ["login", "mail", "cache"]),
    ("gone", ["login", "mail", "cache"]),
], ids=["none", "one", "both", "one that nobody asked about", "chats", "says nothing", "failed", "no program"])
async def test_the_summary_leaves_out_what_is_known(client, db_session, project, summary, tmp_path, answer, kept):
    """What nobody asked Claude about is new, whatever it says."""
    proposed = (await summary(answer))["data"]["proposed"].splitlines()
    assert proposed[0].startswith("## ")
    assert [line.split("`")[1].removesuffix(".py") for line in proposed[1:]] == kept
    assert [line.split(".")[0] for line in proposed[1:]] == [str(n + 1) for n in range(len(kept))]

    assert (await client.post("/api/projects/app/apply-progress")).status_code == 200
    text = (tmp_path / "app" / "PROGRESS.md").read_text()
    assert text.startswith("## Before\n1. `login.py` needs a token") and "`mail.py` sends twice" in text
