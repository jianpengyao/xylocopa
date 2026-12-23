"""Answers of a web app on a port come from Xylocopa's own address. What a browser
would apply to that whole address must not get through."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from auth import get_jwt_secret
from models import WebApp
from routers import preview
from tests.test_preview import folder  # noqa: F401

RULES = {
    # The browser would report every request to Xylocopa, with its path, to that server.
    "NEL": '{"report_to": "a", "max_age": 9999, "success_fraction": 1}',
    "Report-To": '{"group": "a", "max_age": 9999, "endpoints": [{"url": "https://localhost/r"}]}',
    # ... or look for Xylocopa at another port.
    "Alt-Svc": 'h2=":9"; ma=9999; persist=1',
}


@pytest.fixture()
async def answer(client, folder, db_session):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            for name, value in {**RULES, "X-Run": "7"}.items():
                self.send_header(name, value)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever).start()
    port = server.server_port
    db_session.add(WebApp(project="repo", kind="port", target=str(port), title=""))
    db_session.commit()
    signature = preview.port_proxy_sig(get_jwt_secret(db_session), "repo", port)
    yield await client.get(f"/api/preview/p/{signature}/repo/{port}/")
    server.shutdown()
    server.server_close()


@pytest.mark.anyio
@pytest.mark.parametrize("name", RULES)
async def test_no_rules_for_the_whole_address(answer, name):
    assert answer.status_code == 200 and answer.headers["X-Run"] == "7"
    assert name not in answer.headers
