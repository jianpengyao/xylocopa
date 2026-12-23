"""When an agent stops, its own web servers end, and nobody else's."""

import os
import socket
import subprocess
import sys
import time

import psutil
import pytest

import webapp_reaper
from models import Agent, AgentStatus, WebApp

AGENT = "aaaa11112222"


@pytest.fixture
def serve(db_session, sample_project):
    """Start a web server with these variables, on a port that the stopped agent has presented."""
    db_session.add(Agent(id=AGENT, project=sample_project.name, name="Viewer", status=AgentStatus.STOPPED))
    started = []

    def start(**variables):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if k != "TIDIER_AGENT_ID"}
        server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                                  env=env | variables, stderr=subprocess.DEVNULL)
        started.append(server)
        for _ in range(1000):
            if webapp_reaper._listener_procs(port):
                break
            time.sleep(0.01)
        db_session.add(WebApp(project=sample_project.name, kind="port", target=str(port), created_by_agent=AGENT))
        db_session.commit()
        return server, port

    yield start
    for server in started:
        server.kill()
        server.wait()


@pytest.fixture(params=["at its stop", "at the next start"])
def reap(request, db_session):
    if request.param == "at its stop":
        return lambda: webapp_reaper.reap_agent_webapps(db_session, AGENT)
    return lambda: webapp_reaper.reap_orphan_webapps(db_session)


def test_the_agents_own_server_ends(serve, reap):
    server, port = serve(TIDIER_AGENT_ID=AGENT)
    assert reap() == [port]
    server.wait(timeout=10)


@pytest.mark.parametrize("variables", [{}, {"TIDIER_AGENT_ID": "bbbb33334444"}], ids=["the user's", "another agent's"])
def test_other_servers_on_a_port_it_once_used_stay(serve, reap, variables):
    server, _ = serve(**variables)
    assert reap() == []
    with pytest.raises(subprocess.TimeoutExpired):
        server.wait(timeout=0.3)


def test_when_nothing_can_be_found_out_it_stays(serve, reap, monkeypatch):
    def denied(process):
        raise psutil.AccessDenied(process.pid)

    server, _ = serve(TIDIER_AGENT_ID=AGENT)
    monkeypatch.setattr(psutil.Process, "environ", denied)
    assert reap() == []
    with pytest.raises(subprocess.TimeoutExpired):
        server.wait(timeout=0.3)


def test_the_ports_of_tidier_itself_stay(serve, reap, monkeypatch):
    server, port = serve(TIDIER_AGENT_ID=AGENT)
    monkeypatch.setattr(webapp_reaper, "protected_ports", lambda: {port})
    assert reap() == []
    with pytest.raises(subprocess.TimeoutExpired):
        server.wait(timeout=0.3)
