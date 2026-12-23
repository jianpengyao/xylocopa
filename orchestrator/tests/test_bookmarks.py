"""Messages that the user keeps in the list of bookmarks of a project."""

import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from models import Agent, BookmarkedMessage, Message, MessageRole, Project

LIST = "/api/projects/app/bookmarks"


@pytest.fixture()
def chat(db_session):
    """Adds messages m0, m1, ... to the chat of an agent: (role, text, metadata)."""
    db_session.add_all(Project(name=name, display_name=name, path=f"/tmp/{name}") for name in ("app", "other"))
    db_session.flush()
    db_session.add_all([Agent(id="aaaa11112222", project="app", name="Fix the tables"),
                        Agent(id="bbbb11112222", project="other", name="b")])
    db_session.flush()

    def add(*messages, agent="aaaa11112222", name="m"):
        for i, (role, content, *meta) in enumerate(messages):
            db_session.add(Message(id=f"{name}{i}", agent_id=agent, role=role, content=content,
                                   meta_json=json.dumps(meta[0]) if meta else None,
                                   created_at=datetime(2026, 1, 1, 0, i, tzinfo=timezone.utc)))
        db_session.commit()
    return add


USER, AGENT = MessageRole.USER, MessageRole.AGENT


def _url(message, project="app"):
    return f"/api/projects/{project}/messages/{message}/bookmark"


@pytest.mark.anyio
async def test_add_change_and_remove(client, db_session, chat):
    chat((USER, "Fix   the\n tables"), (AGENT, "x" * 70))
    added = (await client.post(_url("m0"), json={"user_note": " For the paper "})).json()
    assert (added["title"], added["body"], added["kind"], added["agent_name"]) == (
        "Fix the tables", "For the paper", "message", "Fix the tables")
    assert (await client.post(_url("m1"))).json()["title"] == "x" * 60 + "…"
    assert [b["message_id"] for b in (await client.get(LIST)).json()] == ["m1", "m0"]

    # Again: there is one, and it keeps its note
    assert (await client.post(_url("m0"))).json()["user_note"] == "For the paper"
    assert (await client.post(_url("m0"), json={"user_note": "New"})).json()["user_note"] == "New"
    assert db_session.query(BookmarkedMessage).count() == 2

    changed = await client.patch(f"{LIST}/m0", json={"user_note": "Other"})
    assert changed.json()["body"] == "Other"
    assert (await client.patch(f"{LIST}/m0", json={})).json()["user_note"] == "Other"
    assert (await client.patch(f"{LIST}/m0", json={"user_note": " "})).json()["user_note"] is None

    assert [(await client.delete(_url("m0"))).json()["deleted"] for _ in range(2)] == [True, False]
    assert [b["message_id"] for b in (await client.get(LIST)).json()] == ["m1"]
    assert db_session.get(Message, "m0")


@pytest.mark.anyio
async def test_a_bookmark_belongs_to_one_project(client, db_session, chat):
    chat((USER, "Hi"))
    chat((USER, "Hi"), agent="bbbb11112222", name="other")
    assert (await client.post(_url("none"))).status_code == 404
    assert (await client.post(_url("m0", "none"))).status_code == 404
    assert (await client.post(_url("m0", "other"))).status_code == 400
    assert (await client.post(_url("other0", "other"))).status_code == 200
    assert (await client.get(LIST)).json() == []
    assert (await client.patch(f"{LIST}/other0", json={"user_note": "x"})).status_code == 404
    assert (await client.delete(_url("other0"))).json() == {"deleted": False}
    assert db_session.query(BookmarkedMessage).one().user_note is None


@pytest.mark.anyio
async def test_the_files_of_the_messages_around(client, chat):
    """Two before and two after, each file once."""
    def file(path):
        return {"interactive": [{"tool_input": {"file_path": path}}]}
    chat((USER, "[Attached file: far.png]"), (USER, "[Attached file: before.PNG]"), (AGENT, "a", file("notes.md")),
         (AGENT, "This one", {"display_content": "[Attached file: /tmp/a b.pdf]"}), (AGENT, "[Attached file: notes.md]"),
         (AGENT, "", {"interactive": [{"tool_input": {"path": "after.svg"}}, {}]}), (AGENT, "[Attached file: far2.png]"))
    media = (await client.post(_url("m3"))).json()["media"]
    assert [(m["path"], m["kind"], m["source"]) for m in media] == [
        ("before.PNG", "image", "attachment"), ("notes.md", "file", "tool"), ("/tmp/a b.pdf", "file", "attachment"),
        ("after.svg", "image", "tool")]


@pytest.mark.anyio
@pytest.mark.parametrize("path, kind, title", [
    ("out/plot.png", "image", "plot.png"), ("out/table.csv", "file", "out/table.csv"), (None, "message", "(message)")])
async def test_a_message_without_text(client, chat, path, kind, title):
    chat((AGENT, " ", {"interactive": [{"tool_input": {"file_path": path}}]}))
    shown = (await client.post(_url("m0"))).json()
    assert (shown["kind"], shown["title"]) == (kind, title)


@pytest.mark.anyio
@pytest.mark.parametrize("broken", ["{", "[]", '{"interactive": ["x"]}', "null"])
async def test_metadata_that_can_not_be_read(client, db_session, chat, broken):
    """The bookmark is made without it."""
    chat((USER, "[Attached file: a.png]"))
    db_session.get(Message, "m0").meta_json = broken
    db_session.commit()
    assert [m["path"] for m in (await client.post(_url("m0"))).json()["media"]] == ["a.png"]


@pytest.fixture()
def model(monkeypatch):
    """A stand-in for OpenAI. `model.answer` is what it says; it gets `model.asked`."""
    stand_in = SimpleNamespace(answer='{"summary": "tables fixed", "emoji": "T"}', asked=[], meanwhile=lambda: None)

    async def create(messages, **options):
        stand_in.asked.append(messages[1]["content"])
        stand_in.meanwhile()
        if isinstance(stand_in.answer, Exception):
            raise stand_in.answer
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=stand_in.answer))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(AsyncOpenAI=lambda api_key: client))
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    return stand_in


@pytest.mark.anyio
async def test_a_title_from_the_model(client, chat, model):
    chat((USER, "Too far away"), (USER, "Why are the borders gone?"), (MessageRole.SYSTEM, "Agent resumed"),
         (AGENT, "It was the CSS."), (AGENT, "This one " + "y" * 700), (USER, "Thanks"))
    await client.post(_url("m4"))
    shown, = (await client.get(LIST)).json()
    assert (shown["summary"], shown["summary_emoji"], shown["body"]) == ("tables fixed", "T", "tables fixed")
    asked, = model.asked
    assert "AGENT TASK:\n  Fix the tables" in asked
    assert "This one " + "y" * 591 + "…" in asked
    assert "  user: Why are the borders gone?\n  agent: It was the CSS.\n  user: Thanks" in asked
    assert "Too far" not in asked and "resumed" not in asked
    # The user's own words come first
    assert (await client.patch(f"{LIST}/m4", json={"user_note": "Mine"})).json()["body"] == "Mine"


@pytest.mark.anyio
@pytest.mark.parametrize("answer", [RuntimeError("no network"), "no json", '{"summary": "", "emoji": "T"}'])
async def test_no_title_from_the_model(client, chat, model, answer):
    chat((USER, "Hi"))
    model.answer = answer
    assert (await client.post(_url("m0"))).status_code == 200
    shown, = (await client.get(LIST)).json()
    assert (shown["title"], shown["summary"], shown["body"]) == ("Hi", None, "")


@pytest.mark.anyio
async def test_a_bookmark_removed_while_the_model_thinks(client, db_session, chat, model):
    chat((USER, "Hi"))
    model.meanwhile = lambda: db_session.query(BookmarkedMessage).delete() and db_session.commit()
    assert (await client.post(_url("m0"))).status_code == 200
    assert len(model.asked) == 1 and (await client.get(LIST)).json() == []
