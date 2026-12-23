"""move/convert.py: what a move changes in files, from text to text."""

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import brand
import hook_auth
import project_programs
from routers import agents

ROOT = Path(brand.ROOT)
sys.path.append(str(ROOT / "move"))

import convert  # noqa: E402

CTX = SimpleNamespace(old="/home/ann/xylocopa", new="/home/ann/tidier")
PORTS = {"page": 3000, "backend": 8080, "remote": 8092}
ENV = (
    "# Xylocopa settings\n"
    "HOST_PROJECTS_DIR=/home/ann/xylocopa-projects\n"
    "\n"
    "PORT=8081   # not the usual one\n"
    "FRONTEND_PORT=3000\n"
    "XY_SAFETY_ASK_DIRS='/data/XY_things, host:/x=1'\n"
    "export XYLOCOPA_TELEMETRY=0\n"
    "  XY_REMOTE_MCP_TIER = \"act\"\n"
    "# XY_ALLOWED_HOSTS=.example.com\n"
    "# XY_AGENT_ID is something else\n"
    "GIT_USER_NAME=Xylocopa\n"
    "OPENAI_API_KEY=\n"
)


# --- .env ---

def test_env_changes_names_and_nothing_else():
    text, unknown = convert.env(ENV, PORTS)
    assert unknown == []
    expected = (
        ENV.replace("XY_SAFETY_ASK_DIRS=", "TIDIER_SAFETY_ASK_DIRS=").replace("XYLOCOPA_TELEMETRY", "TIDIER_TELEMETRY")
        .replace("XY_REMOTE_MCP_TIER", "TIDIER_REMOTE_MCP_TIER").replace("XY_ALLOWED_HOSTS", "TIDIER_ALLOWED_HOSTS")
    )
    assert text == expected + "\n# As it was in Xylocopa\nTIDIER_REMOTE_MCP_PORT=8092\n"


def test_env_a_second_time_changes_nothing():
    text, _ = convert.env(ENV, PORTS, "/home/ann/xylocopa-projects")
    assert convert.env(text, PORTS, "/home/ann/xylocopa-projects") == (text, [])


def test_env_writes_the_ports_and_the_projects_folder_that_were_defaults():
    text, _ = convert.env("PORT=\r\nA=1", PORTS, "/home/ann/xylocopa-projects")
    assert text == ("PORT=8080\r\nA=1\r\n\r\n# As it was in Xylocopa\r\nFRONTEND_PORT=3000\r\n"
                    "TIDIER_REMOTE_MCP_PORT=8092\r\nHOST_PROJECTS_DIR=/home/ann/xylocopa-projects\r\n")
    assert convert.env("", PORTS)[0].startswith("# As it was in Xylocopa\nPORT=8080\n")


def test_env_names_the_settings_that_nobody_knows_and_leaves_them():
    text, unknown = convert.env("XY_FOO=secret\nXYLOCOPA_BAR=1\nXY_FOO=2\nMY_XY_THING=1\nAHIVE_X=1\n", PORTS)
    assert unknown == ["XY_FOO", "XYLOCOPA_BAR"]
    assert text.startswith("XY_FOO=secret\nXYLOCOPA_BAR=1\nXY_FOO=2\nMY_XY_THING=1\nAHIVE_X=1\n")


def test_every_setting_that_the_app_reads_is_known():
    files = [*ROOT.glob("orchestrator/*.py"), *ROOT.glob("orchestrator/routers/*.py"), *ROOT.glob("orchestrator/hooks/*"),
             ROOT / ".env.example"]
    read = re.compile(r"""(?:getenv\(|environ\.get\(|environ\[|\$\{)["']?TIDIER_(\w+)|^#? ?TIDIER_(\w+)=""", re.MULTILINE)
    names = {a or b for file in files if file.is_file() for a, b in read.findall(file.read_text())}
    assert len(names) > 10
    assert names - convert.SETTINGS == {"AGENT_ID", "HOOK_NONCE", "ROOT"}  # of an agent, and of a script


# --- .mcp.json ---

def _mcp(servers, **more):
    return json.dumps({"mcpServers": servers, **more}, indent=2) + "\n"


OLD_SERVER = {"command": "python3", "args": ["/home/ann/xylocopa/orchestrator/mcp_server.py"]}
NEW_SERVER = {"command": "python3", "args": ["/home/ann/tidier/orchestrator/mcp_server.py"]}
OTHER = {"command": "npx", "args": ["other"], "env": {"NAME": "é"}}


def test_mcp_replaces_our_entry_in_its_place():
    text = _mcp({"a": OTHER, "xylocopa": OLD_SERVER, "b": OTHER}, more=1).replace("\\u00e9", "é")
    result = convert.mcp(text, CTX)
    assert result == text.replace('"xylocopa":', '"tidier":').replace("/ann/xylocopa/", "/ann/tidier/")
    assert json.loads(result)["mcpServers"]["tidier"] == NEW_SERVER == project_programs.own_server(CTX.new)
    assert convert.mcp(result, CTX) is None


def test_mcp_takes_the_place_of_an_entry_from_the_trial():
    servers = {"tidier": {"command": "x"}, "agenthive": OLD_SERVER, "xylocopa": OLD_SERVER}
    assert json.loads(convert.mcp(_mcp(servers), CTX))["mcpServers"] == {"tidier": NEW_SERVER}


@pytest.mark.parametrize("text", [
    _mcp({"xylocopa": {"command": "python3", "args": ["orchestrator/mcp_server.py"]}}),  # the old repository itself
    _mcp({"xylocopa": {"command": "python3", "args": ["/srv/xylocopa/orchestrator/mcp_server.py"]}}),
    _mcp({"mine": OLD_SERVER}),
    _mcp({"xylocopa": "x"}), '{"mcpServers": []}', "[]", "{", "",
])
def test_mcp_leaves_everything_else(text):
    assert convert.mcp(text, CTX) is None


# --- Hooks ---

def _old_hook(**more):
    return {"type": "http", "url": "http://localhost:8080/api/hooks/agent-stop",
            "headers": {"X-Agent-Id": "$XY_AGENT_ID", "X-Xy-Hook-Nonce": "$XY_HOOK_NONCE"},
            "allowedEnvVars": ["XY_AGENT_ID", "AHIVE_AGENT_ID", "XY_HOOK_NONCE"], **more}


def test_settings_of_a_project():
    safety = "/home/ann/xylocopa/orchestrator/routers/../hooks/pretooluse-safety.py --ask http://localhost:8080/api/x"
    own = {"type": "command", "command": "/home/ann/my-hook.sh $XY_AGENT_ID"}
    data = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": safety}, own]}],
                      "Stop": [{"hooks": [_old_hook(timeout=5)]}]},
            "permissions": {"allow": ["Bash(ls)", "mcp__xylocopa__task_list"], "deny": ["mcp__xylocopa"]},
            "enabledMcpjsonServers": ["xylocopa", "b"], "model": "x"}
    text = json.dumps(data, indent=4)
    result = convert.settings(text, CTX)
    assert not result.endswith("\n") and '\n    "hooks"' in result
    new = json.loads(result)
    bash, stop = new["hooks"]["PreToolUse"][0], new["hooks"]["Stop"][0]["hooks"][0]
    assert bash["hooks"] == [{"type": "command", "command": safety.replace("/ann/xylocopa/", "/ann/tidier/")}, own]
    assert stop["headers"] == {"X-Agent-Id": "$TIDIER_AGENT_ID", hook_auth.NONCE_HEADER: "$TIDIER_HOOK_NONCE"}
    assert stop["allowedEnvVars"] == ["TIDIER_AGENT_ID", "TIDIER_HOOK_NONCE"]
    assert stop["timeout"] == 5 and new["model"] == "x"
    assert new["permissions"] == {"allow": ["Bash(ls)", "mcp__tidier__task_list"], "deny": ["mcp__tidier"]}
    assert new["enabledMcpjsonServers"] == ["tidier", "b"]
    assert convert.settings(result, CTX) is None


def test_settings_of_the_user_get_the_session_hook_once(monkeypatch):
    old = {"hooks": [{"type": "command", "command": "/home/ann/xylocopa/orchestrator/routers/../hooks/session-start.sh"}]}
    new = {"hooks": [{"type": "command", "command": "/home/ann/tidier/orchestrator/routers/../hooks/tidier-session-start.sh"}]}
    mine = {"hooks": [{"type": "command", "command": "echo hi"}]}
    for before in ([mine, old], [old, mine, new], [mine, new, old]):
        result = json.loads(convert.settings(json.dumps({"hooks": {"SessionStart": before}}), CTX))["hooks"]["SessionStart"]
        assert sorted(map(str, result)) == sorted(map(str, [mine, new]))
        assert agents._without_own_session_hook(result) == [mine]  # the app knows it as its own


@pytest.mark.parametrize("text", [
    '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/srv/home/ann/xylocopa/orchestrator/hooks/a.py"}]}]}}',
    '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/home/ann/xylocopa/mine.sh"}]}]}}',
    '{"hooks": {"Stop": [{"hooks": [{"type": "http", "url": "https://example.com/", "headers": {"A": "$XY_AGENT_ID"}}]}]}}',
    '{"hooks": {"Stop": [1, {"hooks": null}], "X": 3}, "permissions": {"allow": ["Bash(xylocopa)", 5]}}',
    '{"hooks": []}', "[]", "{", "",
])
def test_settings_leaves_everything_else(text):
    assert convert.settings(text, CTX) is None


# --- pm2, templates, git ---

def test_pm2_list_without_the_old_processes():
    entries = [{"name": "xylocopa-backend", "pm_cwd": "/home/ann/xylocopa/orchestrator"},
               {"name": "xylocopa", "pm_cwd": "/home/ann/xylocopa-projects/x"}, {"name": "tidier-backend", "pm_cwd": "/home/ann/tidier"}]
    result = convert.pm2(json.dumps(entries, indent=2), CTX)
    assert json.loads(result) == entries[1:]
    assert convert.pm2(result, CTX) is None and convert.pm2("{", CTX) is None


def test_templates_get_the_new_names():
    text = ('"headers": {"X-Agent-Id": "$XY_AGENT_ID"},\n"allowedEnvVars": ["XY_AGENT_ID", "AHIVE_AGENT_ID"]\n'
            "Xylocopa: mcp__xylocopa__task_list, ~/xylocopa/docs, ~/xylocopa-projects, .xylo-internal/, .xylocopa/uploads\n")
    assert convert.template(text) == (
        '"headers": {"X-Agent-Id": "$TIDIER_AGENT_ID"},\n"allowedEnvVars": ["TIDIER_AGENT_ID"]\n'
        "Tidier: mcp__tidier__task_list, ~/tidier/docs, ~/xylocopa-projects, .tidier-internal/, .tidier/uploads\n")
    assert convert.template(agents._DEFAULT_AGENT_HOOKS_JSON) == agents._DEFAULT_AGENT_HOOKS_JSON


def test_git_exclude():
    text = convert.exclude("# comment\n/data\n*.tmp")
    assert text == "# comment\n/data\n*.tmp\n/backups\n/certs\n/logs\n/ecosystem.config.cjs.moved\n"
    assert convert.exclude(text) == text
    assert convert.exclude("") == "/data\n/backups\n/certs\n/logs\n/ecosystem.config.cjs.moved\n"
