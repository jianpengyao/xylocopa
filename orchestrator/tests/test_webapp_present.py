"""The tool with which an agent shows a web app as a card in its chat."""

import json

import pytest
from sqlalchemy.orm import sessionmaker

import mcp_server
from models import Agent, AgentStatus, Message, Project, WebApp

PAGE = "webapps/viewer/index.html"


@pytest.fixture()
def present(db_session, db_engine, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "_WriteSession", sessionmaker(bind=db_engine))
    monkeypatch.setattr(mcp_server, "BACKEND_PORT", 1)  # not the app that runs on this computer
    for page in (PAGE, ".claude/report.html", "index.html"):
        (tmp_path / "app" / page).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "app" / page).write_text("<p>")
    (tmp_path / "outside.html").write_text("<p>")
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.flush()
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.IDLE))
    db_session.commit()
    return lambda target, **more: mcp_server.webapp_present(target, agent_id="aaaa11112222", **more)


def _card(db):
    message = db.query(Message).order_by(Message.created_at.desc()).first()
    return json.loads(message.meta_json)["webapp"] if message else None


@pytest.mark.parametrize("target, shown", [
    (PAGE, PAGE), ("./" + PAGE, PAGE), ("webapps//viewer/./index.html", PAGE), ("webapps/../index.html", "index.html"),
    # Lost its first dot, and was not found.
    (".claude/report.html", ".claude/report.html"),
])
def test_a_page_of_the_project(db_session, present, target, shown):
    assert not present(target, title="Report").startswith("Error")
    card = _card(db_session)
    assert (card["kind"], card["target"], card["title"]) == ("static", shown, "Report")
    assert db_session.query(WebApp).one().target == shown


def test_an_absolute_path(db_session, present, tmp_path):
    present(str(tmp_path / "app" / PAGE))
    assert _card(db_session)["target"] == PAGE


def test_a_page_in_a_worktree(db_session, present, tmp_path):
    """Most tasks run in one. A relative path is looked up in the project."""
    page = tmp_path / "app/.claude/worktrees/fix/webapps/tides/index.html"
    page.parent.mkdir(parents=True)
    page.write_text("<p>")
    assert "absolute path" in present("webapps/tides/index.html")
    assert not present(str(page)).startswith("Error")
    assert _card(db_session)["target"] == ".claude/worktrees/fix/webapps/tides/index.html"


@pytest.mark.parametrize("target", ["../outside.html", "webapps/../../outside.html", "none.html", "/etc/none.html"])
def test_no_card_for_a_page_that_is_not_there(db_session, present, target):
    assert present(target).startswith("Error")
    assert _card(db_session) is None and db_session.query(WebApp).count() == 0


def test_a_second_card_of_the_same_page_is_the_same_app(db_session, present):
    present(PAGE, title="Old")
    present("./" + PAGE, title="New")
    assert db_session.query(WebApp).one().title == "New"
    assert db_session.query(Message).count() == 2


def test_a_port_and_a_url(db_session, present, monkeypatch):
    monkeypatch.setattr(mcp_server, "_port_proxy_sig", lambda project, port: "signature")
    present("6006")
    card = _card(db_session)
    assert card["kind"] == "port" and card["src"] == "/api/preview/p/signature/app/6006/"
    present("https://example.com/run")
    assert _card(db_session)["src"] == "https://example.com/run"
    assert present("80", kind="port").startswith("Error")
