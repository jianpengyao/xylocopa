"""brand.json is the place for the names of the app. Some files can't read it: they agree with it."""

import json
from pathlib import Path

import pytest

import brand
import hook_auth
import project_programs
import route_helpers
from routers import agents, tasks

ROOT = Path(brand.ROOT)
NOW, PORTS = brand.NOW, brand.PORTS
AGENT_ID, NONCE = NOW.var("AGENT_ID"), NOW.var("HOOK_NONCE")

SPELLED_OUT = {
    "orchestrator/hooks/pretooluse-safety.py": [
        f'"{AGENT_ID}"', f'"{NONCE}"', f'"{hook_auth.NONCE_HEADER}"'],
    ".env.example": [
        f"\nPORT={PORTS['backend']}\n", f"\nFRONTEND_PORT={PORTS['page']}\n", f"REMOTE_MCP_PORT={PORTS['remote']}\n",
        f"/{NOW.projects_folder}\n", f"GIT_USER_NAME={NOW.name} ", f"GIT_USER_EMAIL={NOW.git_email} "],
    NOW.slug: [f"pm2 logs {NOW.slug}-backend ", f"pm2 logs {NOW.slug}-frontend "],
}


@pytest.mark.parametrize("file", SPELLED_OUT)
def test_files_with_the_name_in_them(file):
    text = (ROOT / file).read_text()
    assert [part for part in SPELLED_OUT[file] if part not in text] == []


def test_the_session_start_hook():
    text = next((ROOT / "orchestrator" / "hooks").glob("*tidier-session-start.sh")).read_text()
    for part in (f'AGENT_ID="${{{AGENT_ID}:-}}"', f"{hook_auth.NONCE_HEADER}: %s\\n' \"${{{NONCE}:-}}\"",
                 f'PORT="${{PORT:-{PORTS["backend"]}}}"', f'"{route_helpers.session_signal_path("${AGENT_ID}")}"',
                 f'mkdir -p "{agents.PENDING_UNLINKED_DIR}"', f'open("{agents.PENDING_UNLINKED_DIR}/pane-"'):
        assert part in text


def test_names_in_json_files():
    servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
    assert servers == {NOW.slug: project_programs.own_server("")}
    package = json.loads((ROOT / "package.json").read_text())
    assert package["name"] == f"create-{NOW.slug}" and "brand.json" in package["files"]


def test_names_in_texts_for_agents():
    hooks = json.loads(agents._DEFAULT_AGENT_HOOKS_JSON)
    sent = {hook["headers"]["X-Agent-Id"] for groups in hooks.values() for group in groups
            for hook in group["hooks"] if hook["type"] == "http"}
    assert sent == {f"${AGENT_ID}"}
    assert f"`mcp__{NOW.slug}__task_dispatch`" in Path(tasks.__file__).read_text()


def test_the_page_that_dropbox_sends_people_back_to():
    """GitHub serves docs/ at this address. Dropbox knows it, and nobody can link with another one.
    If the repository gets a new name: FOR THE MAINTAINER in dropbox_sync/__init__.py."""
    account, repo = NOW.repo.split("/")
    address = f"https://{account}.github.io/{repo}/oauth/dropbox/"
    assert f'os.getenv("DROPBOX_RELAY_URL", "{address}")' in (ROOT / "orchestrator" / "config.py").read_text()
    assert address in (ROOT / "orchestrator" / "dropbox_sync" / "__init__.py").read_text()
    page = (ROOT / "docs" / "oauth" / "dropbox" / "index.html").read_text()
    assert "./relay.js" in page and NOW.name in page and "xylocopa" not in page.lower()


def test_no_two_names_have_the_same_beginnings():
    for field in ("slug", "prefix", "session_token", "duet_token", "internal_project"):
        assert len({getattr(b, field) for b in brand.ALL}) == len(brand.ALL)
