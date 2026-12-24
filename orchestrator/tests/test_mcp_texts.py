"""What Claude reads about the tools: it follows these texts to the letter, so
what they name has to exist, and they have to arrive whole."""

import re
from typing import get_args

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import mcp_remote
import mcp_server
from config import DEFAULT_CLAUDE_MODEL, VALID_MODELS
from models import Base, Probe, Project, Task, TaskStatus
from schemas import TaskCreate

# Claude Code cuts the instructions of a server, and the descriptions of tools
# that it loads at the start, after this many characters. It doesn't say so.
CUT = 4096

SERVERS = {"local": mcp_server.server,
           **{tier: mcp_remote.build_server(tier, None, 8441) for tier in mcp_remote.TIERS}}
TEXTS = {f"{name}: {tool.name if tool else 'instructions'}": tool.description if tool else server.instructions
         for name, server in SERVERS.items() for tool in (None, *server._tool_manager.list_tools())}
LOCAL_TOOLS = {tool.name for tool in mcp_server.server._tool_manager.list_tools()}


@pytest.mark.parametrize("where", TEXTS)
def test_no_text_is_cut(where):
    assert 0 < len(TEXTS[where]) <= CUT


@pytest.mark.parametrize("where", TEXTS)
def test_plain_words(where):
    text = TEXTS[where].replace(Probe.ENVELOPE_FOOTER, "")
    assert "orchestrator" not in text.lower() and not re.search("[\u2013\u2014]", text)


def test_the_tools_they_name_exist():
    words = {w for text in TEXTS.values()
             for w in re.findall(r"\b(?:project|task|session|agent|probe|webapp|dropbox|system)_[a-z_]+\b", text)}
    arguments = {arg for server in SERVERS.values() for tool in server._tool_manager.list_tools()
                 for arg in tool.parameters["properties"]}
    assert words - arguments <= LOCAL_TOOLS | set(mcp_remote.tools_for_tier("act"))


def test_no_tool_can_destroy_anything():
    """docs/agent-mcp-tools.md promises it for the names."""
    forbidden = {"delete", "archive", "kill", "force", "reset", "drop", "wipe", "clean", "cancel",
                 "stop", "purge", "restore", "truncate", "restart"}
    assert not [name for name in LOCAL_TOOLS if forbidden & set(name.split("_"))]
    said = mcp_server.server.instructions
    assert "none of them deletes, archives, stops or restarts anything" in said and "ask the user" in said


def test_the_mark_of_a_deletion_is_the_one_of_the_hook():
    assert "`# ask user: " in mcp_server.server.instructions


def test_results_are_shown_in_the_app():
    """The artifact tools of Claude Code ask an agent to publish by itself. Here that is for the user to say."""
    said = mcp_server.server.instructions
    assert "belongs in this app, not in a claude.ai artifact" in said and "only when the user asks for one" in said
    assert "some still call it xylo." in said  # "show it in the xylo web app"


def _version(model):
    family, *numbers = model.removeprefix("claude-").split("-")
    return family, tuple(int(n) for n in numbers if len(n) < 8)


def test_the_models_they_name():
    named = {m for text in TEXTS.values() for m in re.findall(r"claude-[a-z]+-\d[\d-]*", text)}
    assert named <= VALID_MODELS
    newest = {}
    for model in VALID_MODELS:
        family, version = _version(model)
        newest[family] = max(newest.get(family, ((), "")), (version, model))
    guide = mcp_server.task_create.__doc__
    assert all(f"- {model} " in guide for _, model in newest.values())
    assert f"- {DEFAULT_CLAUDE_MODEL}    → the default" in guide


def test_the_effort_levels_they_name():
    levels = " | ".join(get_args(get_args(TaskCreate.model_fields["effort"].annotation)[0]))
    assert levels in mcp_server.task_create.__doc__ and levels in mcp_remote.task_create.__doc__
    assert levels.replace(" ", "") in mcp_server.task_update.__doc__


def test_a_probe_arrives_as_described():
    for part in (Probe.ENVELOPE_PREFIX, Probe.ENVELOPE_FOOTER, f"{Probe.MAX_MESSAGE_LEN:,} characters"):
        assert part in " ".join(mcp_server.probe_create.__doc__.split())


# -- what the texts promise ---------------------------------------------------

LONG = "".join(f"{n}. Step number {n} of the export.\n" for n in range(400))


@pytest.fixture()
def tasks(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'orchestrator.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Project(name="demo", display_name="Demo", path=str(tmp_path / "demo")))
        db.flush()
        db.add(Task(id="t1inbox00001", project_name="demo", title="Export", description=LONG,
                    model="claude-opus-5-6", effort="high", status=TaskStatus.INBOX))
        db.commit()
    monkeypatch.setattr(mcp_server, "DB_PATH", str(tmp_path / "orchestrator.db"))
    monkeypatch.setattr(mcp_server, "_WriteSession", None)

    def task():
        with Session() as db:
            return db.get(Task, "t1inbox00001")
    yield task
    engine.dispose()


def test_a_long_description_can_be_added_to(tasks):
    """task_update replaces it, so task_get has to show all of it."""
    assert LONG in mcp_server.task_get("t1inbox00001")
    mcp_server.task_update("t1inbox00001", description=LONG + "Files are UTF-8.")
    assert tasks().description == LONG + "Files are UTF-8."


@pytest.mark.parametrize("wrong", [{"model": "claude-opus-5.6"}, {"effort": "extreme"},
                                   {"title": "x" * 301}, {"description": "x" * 50_001}])
def test_an_update_has_the_limits_of_a_new_task(tasks, wrong):
    """An unknown model was stored, and the task ran as another one."""
    said = mcp_server.task_update("t1inbox00001", project="demo", **{"title": "New", **wrong})
    assert said.startswith("Validation error")
    if "model" in wrong:
        assert DEFAULT_CLAUDE_MODEL in said
    task = tasks()
    assert (task.title, task.description, task.model, task.effort) == ("Export", LONG, "claude-opus-5-6", "high")


def test_a_right_update_still_goes_through(tasks):
    assert "effort=ultracode" in mcp_server.task_update("t1inbox00001", model="claude-haiku-5-5", effort="ultracode")
    assert (tasks().model, tasks().effort, tasks().title) == ("claude-haiku-5-5", "ultracode", "Export")
