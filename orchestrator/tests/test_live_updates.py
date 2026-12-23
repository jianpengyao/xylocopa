"""The WebSocket of the open pages: who gets events, and who counts as looking
at an agent, so that it needs no push."""

import asyncio
import json
import os
import pty
import subprocess
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import anyio
import pytest
from starlette.testclient import TestClient

import main
import websocket
from agent_dispatcher import AgentDispatcher
from models import Agent, AgentStatus, Project
from tests.background import until
from websocket import ConnectionManager, ws_manager

A, B = "aaaa11112222", "bbbb11112222"


class Page:
    """An open page, as the server sees it."""
    client = "test"

    def __init__(self, stuck=False):
        self.stuck, self.events, self.closed = stuck, [], False

    async def accept(self):
        pass

    async def send_text(self, text):
        await asyncio.sleep(100 if self.stuck else 0)
        self.events.append(json.loads(text)["type"])

    async def close(self, *args, **kwargs):
        self.closed = True


@pytest.fixture()
def pages(monkeypatch):
    """The manager of the pages, with none open. A page has 0.05 instead of 5 seconds."""
    manager = ConnectionManager()
    monkeypatch.setattr(websocket, "ws_manager", manager)
    monkeypatch.setattr(websocket, "_SEND_TIMEOUT", 0.05)
    return manager


@pytest.mark.anyio
@pytest.mark.parametrize("send", ["broadcast", "ping"])
async def test_a_page_that_takes_nothing_holds_up_no_other(pages, send):
    """It got no more events, but its socket stayed open and answered pings: after
    a bad connection the page looked alive and never changed again."""
    good, stuck = Page(), Page(stuck=True)
    await pages.connect(stuck)
    await pages.connect(good)
    if send == "ping":
        await pages.prune_stale()
    else:
        assert await pages.broadcast("agent_update", {"agent_id": A}) == 1
    assert pages.active == [good] and len(good.events) == 1
    await until(lambda: stuck.closed)  # so the page connects again
    assert not good.closed


@pytest.fixture()
def agent(db_session, pages, monkeypatch, tmp_path):
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path)))
    db_session.flush()
    agent = Agent(id=A, project="app", name="Tables", status=AgentStatus.EXECUTING)
    db_session.add(agent)
    db_session.commit()
    return agent


@pytest.fixture()
def dispatcher(agent, monkeypatch):
    """dispatcher.pushes has the texts that went to the phones."""
    d = AgentDispatcher(MagicMock())
    d.pushes = []
    monkeypatch.setattr("notify.send_push_notification", lambda title, body, url, channel: d.pushes.append(body))
    return d


@pytest.mark.anyio
@pytest.mark.parametrize("windows, pushed", [
    ([], True),
    ([({A}, True)], False),
    ([({A, B}, True)], False),
    ([({B}, True)], True),
    ([({A}, False)], True),
    ([({A}, False), ({B}, True)], True),
    ([({A}, True), ({B}, False)], False),
], ids=["none", "looks", "split view", "other chat", "window in the back", "back and other chat", "one of two looks"])
async def test_a_question_makes_a_push_unless_the_user_looks_at_it(
        db_session, dispatcher, pages, agent, windows, pushed):
    """A chat left open on the computer kept the phone silent while the user was
    in another chat on the phone."""
    page = None
    for viewed, has_focus in windows:
        page = Page()
        await pages.connect(page)
        pages.set_viewing(page, viewed, has_focus)
    assert dispatcher._bump_unread_and_notify_interactive(A, "Which table?") is pushed
    db_session.refresh(agent)
    assert (dispatcher.pushes, agent.unread_count) == ((["Which table?"], 1) if pushed else ([], 0))
    assert agent.last_message_preview == "Which table?"

    if page and not pushed:
        for page in list(pages.active):
            pages.disconnect(page)
        assert dispatcher._bump_unread_and_notify_interactive(A, "And now?") is True


@pytest.mark.anyio
async def test_no_push_while_the_user_is_in_the_tmux_window(db_session, dispatcher, launches, agent, tmp_path):
    agent.tmux_pane = launches._create("td-aaaa1111", str(tmp_path), "claude")
    db_session.commit()

    def look():
        dispatcher._refresh_pane_attached()
        return not dispatcher._bump_unread_and_notify_interactive(A, "Which table?")

    assert not look()
    terminal, inside = pty.openpty()
    user = subprocess.Popen(["tmux", "attach", "-t", "td-aaaa1111"], stdin=inside, stdout=inside, stderr=inside,
                            env={**os.environ, "TERM": "xterm"}, start_new_session=True)
    try:
        await until(look)
        subprocess.run(["tmux", "new-window", "-t", "td-aaaa1111", "sleep 100"], check=True)
        assert not look()  # in another window of the session
    finally:
        user.kill()
        user.wait()
        os.close(terminal)
        os.close(inside)


@pytest.mark.anyio
@pytest.mark.parametrize("fields, unread, pushed", [
    ({"muted": True}, 1, False),
    ({"deferred_to": timedelta(hours=1)}, 1, False),
    ({"deferred_to": -timedelta(hours=1)}, 1, True),
    ({"is_subagent": True}, 0, False),
], ids=["muted", "snoozed", "snooze is over", "subagent"])
async def test_who_makes_no_push(db_session, dispatcher, agent, fields, unread, pushed):
    for name, value in fields.items():
        setattr(agent, name, datetime.now(timezone.utc) + value if name == "deferred_to" else value)
    db_session.commit()
    dispatcher._bump_unread_and_notify_interactive(A, "Which table?")
    db_session.refresh(agent)
    assert (agent.unread_count, bool(dispatcher.pushes)) == (unread, pushed)


def _receive(ws):
    async def _next():
        with anyio.fail_after(10):
            return await ws._send_rx.receive()
    return json.loads(ws.portal.call(_next)["text"])


def test_what_a_page_and_the_server_say_to_each_other(agent, dispatcher, monkeypatch):
    monkeypatch.setattr(main.app.state, "agent_dispatcher", dispatcher, raising=False)
    monkeypatch.setattr(websocket, "ws_manager", ws_manager)
    dispatcher._generating_agents.add(A)

    def say(ws, text):
        """The answer to a ping comes after the text was read."""
        for part in (text, "ping"):
            ws.send_text(part if isinstance(part, str) else json.dumps(part))
        assert _receive(ws) == {"type": "pong"}

    with TestClient(main.app).websocket_connect("/ws/status", headers={"host": "localhost"}) as ws:
        first = _receive(ws)
        assert (first["type"], first["data"]) == ("generating_agents", {"agent_ids": [A]})
        say(ws, "no json {")
        say(ws, {"type": "viewing", "agent_ids": [A, B], "has_focus": True, "primary_agent_id": A})
        assert ws_manager.active_primary_agents() == {A}
        say(ws, {"type": "viewing", "agent_ids": [A, B], "has_focus": True})  # an old page doesn't say which
        assert ws_manager.active_primary_agents() == {A}
        say(ws, {"type": "viewing", "agent_ids": [A, B], "has_focus": False})
        assert ws_manager.active_primary_agents() == set()
        say(ws, {"type": "viewing", "agent_id": B, "has_focus": True, "primary_agent_id": None})  # nobody moves
        assert ws_manager.active_primary_agents() == set()

        ws.portal.call(websocket.emit_agent_update, A, "EXECUTING", "app")
        event = _receive(ws)
        assert event["type"] == "agent_update"
        assert (event["data"]["name"], event["data"]["unread_count"]) == ("Tables", 0)
    assert ws_manager.active_primary_agents() == set()


@pytest.mark.parametrize("tool, output, is_error, summary", [
    ("Bash", "one\ntwo\nlast", False, "last (3 lines)"),
    ("Bash", "only", False, "only"),
    ("Bash", "\n", False, "done (no output)"),
    ("Bash", "\n  no such file\nmore", True, "error: no such file"),
    ("Bash", " ", True, "error"),
    ("Read", "a\nb", False, "2 lines"),
    ("Grep", "a\nb", False, "2 matches"),
    ("Grep", "", False, "no matches"),
    ("Glob", "a\n\nb", False, "2 files"),
    ("Glob", "", False, "no files"),
    ("Agent", "long " * 100, False, "done"),
    ("Edit", "The file was changed", False, "done"),
    ("Other", "short", False, "short"),
    ("Other", "", False, "done"),
    ("Other", "x" * 60, False, "done (60 chars)"),
])
@pytest.mark.anyio
async def test_the_line_below_a_tool(pages, monkeypatch, tool, output, is_error, summary):
    sent = []
    monkeypatch.setattr(pages, "broadcast", lambda kind, data: sent.append(data) or asyncio.sleep(0))
    await websocket.emit_tool_activity(A, tool, "end", tool_output=output, is_error=is_error)
    assert sent[0]["output_summary"] == summary
