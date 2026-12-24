"""Web apps that agents show: pages of a project, and services on a port.

Their scripts run in a sandbox, away from the login, but may send what they read
to any server.
"""

import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy.orm import Session

import config
from auth import get_jwt_secret
from models import Project, WebApp
from routers import preview

PAGES = [
    "app/index.html", "app/data.json", "app/my.keys.js", "app/environment.json", "app/keyboard.csv",
    "app/.assets/a.css", ".well-known/x", ".tmp/plot.html",
    ".claude/worktrees/w1/app/index.html", ".tidier/uploads/ab12_report.html",
    ".github/pages/index.html", ".gitbook/assets/plan.svg",
    "app/settings.json", "app/tokens.json", "app/tokenizer.json", "app/terraform.json",
]
SECRETS = [
    ".env", ".env.local", ".envrc", "sub/.env", "prod.env", ".ENV", ".env/bin/activate",
    ".git/config", ".git", ".claude/worktrees/w1/.git", ".git-credentials", ".git.bak/config",
    ".ssh/config", "id_ed25519", "id_rsa.bak", "certs/server.key", "certs/Server.PEM", "a.p12",
    ".aws/credentials", ".netrc", ".npmrc", ".pypirc", ".mcp.json", ".claude/settings.local.json",
    ".streamlit/secrets.toml", "credentials.json", ".credentials.json", "secrets.yaml",
    "terraform.tfstate", "infra/terraform.tfstate.backup", "prod.tfvars", "prod.auto.tfvars.json", ".htpasswd", "home.kdbx",
    "client_secret_123.apps.googleusercontent.com.json", "token.json", "release.jks", "release.keystore", "server.ppk", "AuthKey_1.p8",
    ".claude/settings.json", ".claude/worktrees/w1/.claude/settings.json",
]


@pytest.fixture()
def folder(tmp_path, db_session):
    root = tmp_path / "repo"
    root.mkdir()
    db_session.add(Project(name="repo", display_name="Repo", path=str(root)))
    db_session.commit()
    return root


@pytest.fixture()
async def page(client, folder):
    """What a page of the project gets for a path."""
    token = (await client.post("/api/preview/token", json={"project": "repo"})).json()["token"]

    async def get(path):
        return await client.get(f"/api/preview/t/{token}/repo/{path}", headers={"Origin": "null"})
    return get


@pytest.mark.anyio
@pytest.mark.parametrize("path", PAGES)
async def test_page_loads_its_files(page, folder, path):
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text("content")
    response = await page(path)
    assert response.status_code == 200 and response.text.endswith("content")


@pytest.mark.anyio
@pytest.mark.parametrize("path", SECRETS)
async def test_page_can_not_read_secrets(page, folder, path):
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_text("password")
    (folder / "app").mkdir()
    (folder / "app" / "data.txt").symlink_to(folder / path)
    for url in (path, "app/data.txt"):
        response = await page(url)
        assert response.status_code == 403 and "password" not in response.text


@pytest.mark.anyio
async def test_page_loads_the_light_of_a_3d_scene(page, folder):
    """Babylon.js calls these files .env, like the files that hold passwords."""
    light = b"\x86\x16\x87\x96\xf6\xd6\x96\x36" + b"{}"
    (folder / "studio.env").write_bytes(light)
    assert (await page("studio.env")).content == light
    (folder / ".git").mkdir()
    (folder / ".git" / "studio.env").write_bytes(light)
    assert (await page(".git/studio.env")).status_code == 403


@pytest.mark.anyio
async def test_page_stays_in_its_project(page, folder):
    (folder / "app").mkdir()
    (folder / "app" / "index.html").write_text("content")
    assert (await page("app")).text.endswith("content")
    assert (await page("app/")).text.endswith("content")

    (folder.parent / "bashrc").write_text("mine")
    (folder / "a.txt").symlink_to("../bashrc")
    (folder / "linked").mkdir()
    (folder / "linked" / "index.html").symlink_to("../../bashrc")
    for path in ("a.txt", "linked/index.html", "linked/", "linked", "..%2fbashrc"):
        response = await page(path)
        assert response.status_code == 400 and "mine" not in response.text, path


@pytest.mark.anyio
async def test_page_can_not_read_tidiers_own_data(client, db_session):
    """Tidier's folder can be a project, too."""
    db_session.add(Project(name="self", display_name="Self", path=config._PROJECT_ROOT))
    db_session.commit()
    token = (await client.post("/api/preview/token", json={"project": "self"})).json()["token"]
    for path, status in [("data/orchestrator.db", 403), ("data/remote_mcp/x.json", 403), ("package.json", 200)]:
        assert (await client.get(f"/api/preview/t/{token}/self/{path}")).status_code == status, path
    # Database and backups can be anywhere; in tests they aren't in this folder.
    for path in (config.DB_PATH, os.path.join(config.BACKUP_DIR, "b.zip")):
        assert preview._may_hold_secrets(os.path.realpath(path), os.sep), path


@pytest.fixture()
async def service(client, folder, db_session):
    """A web app on a port: its address behind the proxy, and the paths it was asked for."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            for name, value in (("Set-Cookie", "a=1; Path=/"), ("Set-Cookie", "b=2"), ("X-Run", "7"),
                                ("Clear-Site-Data", '"storage"'), ("Strict-Transport-Security", "max-age=99"),
                                ("Content-Type", "text/plain")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(b"content")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever).start()
    port = server.server_port
    db_session.add(WebApp(project="repo", kind="port", target=str(port), title=""))
    db_session.commit()
    signature = preview.port_proxy_sig(get_jwt_secret(db_session), "repo", port)
    yield f"/api/preview/p/{signature}/repo/{port}", asked
    server.shutdown()
    server.server_close()


@pytest.mark.anyio
async def test_service_can_not_change_tidiers_address(client, service):
    """The browser would apply these headers to all of Tidier: clear-site-data removes the login."""
    address, _ = service
    response = await client.get(address + "/")
    assert response.status_code == 200 and response.text == "content"
    assert response.headers["x-run"] == "7" and "sandbox" in response.headers["content-security-policy"]
    for name in ("set-cookie", "clear-site-data", "strict-transport-security"):
        assert name not in response.headers


@pytest.mark.anyio
@pytest.mark.parametrize("path", [
    "/", "/a/b.js", "/run%231.png", "/what%3F.txt", "/50%25.csv", "/a%20b.txt", "/%E5%9B%BE.png",
    "/runs%2Ftrain", "/run%231.png?tag=a%2Fb&x=%23", "/a+b@c:d;e=f,g!$&'()*~.txt",
])
async def test_service_gets_the_path_of_the_browser(client, service, path):
    address, asked = service
    assert (await client.get(address + path)).status_code == 200
    assert asked == [path]


def test_socket_service_gets_the_path_of_the_browser(db_session, folder, monkeypatch):
    from starlette.testclient import TestClient
    from websockets.sync.server import serve

    from main import app

    def answer_with_path(connection):
        connection.send(connection.request.path)

    monkeypatch.setattr(preview, "SessionLocal", lambda: Session(db_session.get_bind()))
    with serve(answer_with_path, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever).start()
        port = server.socket.getsockname()[1]
        db_session.add(WebApp(project="repo", kind="port", target=str(port), title=""))
        db_session.commit()
        signature = preview.port_proxy_sig(get_jwt_secret(db_session), "repo", port)
        path = "/run%231/what%3F?tag=a%2Fb"
        with TestClient(app).websocket_connect(
                f"ws://localhost/api/preview/p/{signature}/repo/{port}{path}") as socket:
            assert socket.receive_text() == path
        server.shutdown()
