"""The agent that sorts the inbox gets its tasks and the names of the tools in its prompt."""

import inspect
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import mcp_server
import routers.agents
from models import Project, Task, TaskStatus


@pytest.fixture()
async def prompt(client, db_session, monkeypatch):
    sent = {}

    async def launch(request, db):
        sent.update(await request.json())
        return SimpleNamespace(id="a1")

    monkeypatch.setattr(routers.agents, "launch_tmux_agent", launch)
    db_session.add(Project(name="app", display_name="App", path="/tmp/app"))
    db_session.flush()
    db_session.add(Task(
        title="看不清", description="too dark\n[Attached file: /u/1.png]", status=TaskStatus.INBOX,
        notify_at=datetime.now() + timedelta(days=1)))
    db_session.commit()
    answer = await client.post("/api/v2/tasks/batch-process", json={})
    assert answer.status_code == 200, answer.text
    return sent["prompt"]


@pytest.mark.anyio
async def test_a_task_with_a_reminder_can_be_sorted(prompt):
    assert "看不清" in prompt and "[Attached file: /u/1.png]" in prompt


@pytest.mark.anyio
async def test_tools_in_the_prompt_exist(prompt):
    tools = set(re.findall(r"mcp__xylocopa__(\w+)", prompt))
    assert {"task_update", "task_dispatch"} <= tools
    assert all(callable(getattr(mcp_server, name, None)) for name in tools)


@pytest.mark.anyio
async def test_task_update_knows_the_fields_in_the_prompt(prompt):
    """FastMCP drops unknown parameters without an error: the task would stay without a project."""
    [fields] = re.findall(r"task_update` with task_id and only the fields that change \((.*?)\)", prompt)
    assert {"task_id", *fields.split(", ")} <= set(inspect.signature(mcp_server.task_update).parameters)
