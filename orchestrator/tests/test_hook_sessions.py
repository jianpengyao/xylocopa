"""Sessions that begin. SessionStart is a global hook, so it also tells of the
Claude that the user starts in a terminal, and of Claude Code's own workers."""

import glob
import os
import subprocess
import time
import uuid

import pytest

from models import Agent, AgentStatus, Message, MessageRole, MessageStatus, Project
from tests.background import until
from tests.claude_session import calls, claude, entry, says, turn_end, user  # noqa: F401

NEW = str(uuid.uuid4())  # of this run: other runs of the tests see the same processes


@pytest.fixture()
async def terminal(client, db_session, tmp_path, launches, monkeypatch):
    """The user starts Claude in a folder. Returns what the Chats page offers to adopt."""
    monkeypatch.setattr("config.BACKUP_DIR", str(tmp_path / "backup"))
    monkeypatch.setattr("routers.agents._UNLINKED_DIR", None)
    for name in ("app", "app2"):
        (tmp_path / name / "src").mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "app")
    db_session.add(Project(name="app", display_name="App", path=str(tmp_path / "app")))
    db_session.commit()

    async def start(folder="app", pane=None, session=NEW, source="startup"):
        answer = await client.post("/api/hooks/agent-session-start", json={"session_id": session, "source": source},
                                   headers={"X-Session-Cwd": str(folder and tmp_path / folder), "X-Tmux-Pane": pane or ""})
        assert (answer.status_code, answer.json()) == (200, {})
        return (await client.get("/api/unlinked-sessions")).json()

    start.pane = launches._create("mine", str(tmp_path), "claude")
    return start


@pytest.mark.anyio
@pytest.mark.parametrize("folder, project", [
    ("app", "app"), ("app/src", "app"), ("app/.claude/worktrees/wt1", "app"), ("link/src", "app"),
    ("app2", None), (".", None), ("", None),
])
async def test_claude_in_the_folder_of_a_project_is_offered(terminal, folder, project):
    offered = await terminal(folder, terminal.pane)
    assert [(s["project_name"], s["session_id"], s["tmux_pane"], s["tmux_session"]) for s in offered] == (
        [(project, NEW, terminal.pane, "mine")] if project else [])


@pytest.mark.anyio
async def test_a_project_inside_another_one_is_meant(terminal, db_session, tmp_path):
    db_session.add(Project(name="inner", display_name="Inner", path=str(tmp_path / "app" / "src")))
    db_session.commit()
    [offered] = await terminal("app/src", terminal.pane)
    assert offered["project_name"] == "inner"


@pytest.mark.anyio
async def test_claude_outside_of_tmux_is_shown_with_the_reason(terminal):
    [offered] = await terminal("app")
    assert (offered["rejected"], offered["reason"], offered["project_name"]) == (True, "missing_tmux_pane", "app")


@pytest.mark.anyio
async def test_a_session_that_was_dismissed_stays_away(terminal, client):
    [offered] = await terminal(pane=terminal.pane)
    key = offered["file"].removesuffix(".json")
    assert (await client.post(f"/api/unlinked-sessions/{key}/drop")).status_code == 200
    assert await terminal(pane=terminal.pane) == []  # the hook again, after a /resume
    [other] = await terminal(pane=terminal.pane, session="another")
    assert other["session_id"] == "another"


@pytest.mark.anyio
async def test_a_session_that_an_agent_has_is_not_offered(terminal, db_session):
    db_session.add(Agent(id="aaaa11112222", project="app", name="a", status=AgentStatus.STOPPED, session_id=NEW))
    db_session.commit()
    assert await terminal(pane=terminal.pane) == []


@pytest.fixture()
def process():
    """Start a program that calls itself claude, in a group of its own."""
    started = []

    def start(script, *arguments, **env):
        started.append(subprocess.Popen(["claude", "-c", script, *arguments], executable="/bin/bash",
                                        env={"PATH": os.environ["PATH"], **env}, start_new_session=True,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return started[-1]

    yield start
    for program in started:
        os.killpg(program.pid, 9)
        program.wait()
    while _runs(NEW):  # a child of it, for the next test
        time.sleep(0.01)


def _runs(word):
    """Whether a program that calls itself claude has the word in its command."""
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            command = open(path, "rb").read()
        except OSError:
            continue  # it has just ended
        if command.startswith(b"claude\0") and word.encode() in command:
            return True
    return False


@pytest.mark.anyio
@pytest.mark.parametrize("worker", ["of an agent", "of the daemon", "fork"])
async def test_claudes_own_workers_are_not_offered(terminal, process, worker):
    """To adopt one would end it and go on with its session in a new terminal."""
    if worker == "of an agent":
        process("sleep 60; :", NEW, TIDIER_AGENT_ID="aaaa11112222")
    elif worker == "of the daemon":
        process('(exec -a claude bash -c "sleep 60; :" "$SID"); :', "daemon", "run", SID=NEW)
    if worker != "fork":
        await until(lambda: _runs(NEW))
    assert await terminal(source="fork" if worker == "fork" else "startup") == []


@pytest.mark.anyio
async def test_the_users_own_claude_is_offered_beside_workers(terminal, process):
    """A process that only mentions the session is none of its own."""
    process("sleep 60; :", f"look at {NEW}", TIDIER_AGENT_ID="aaaa11112222")
    await until(lambda: _runs(NEW))
    assert len(await terminal()) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("resumed, follows", [("its session", True), ("another", False)])
async def test_the_agent_goes_on_in_a_fork_of_its_session(claude, process, resumed, follows):  # noqa: F811
    """Claude Code's daemon compacts so: the old transcript never grows again."""
    old = claude.transcript() if resumed == "its session" else claude.transcript("another")
    process("sleep 60; :", "--fork-session", "--resume", old, NEW, TIDIER_AGENT_ID=claude.id)
    await until(lambda: _runs(NEW))
    claude.write(user("u2", "Go on"), says("a2", "I do."), turn_end("s2"), path=claude.transcript(NEW))
    await claude.hook("SessionStart", session=NEW, pane="", source="startup")
    assert claude.agent().session_id == (NEW if follows else claude.session)
    if follows:
        await until(lambda: claude.chat() == ["Do it", "Done.", "Go on", "I do."])


def sent(claude, text):  # noqa: F811
    """A message from the page that has been typed into the terminal."""
    claude.db.add(Message(id="web1", agent_id=claude.id, role=MessageRole.USER, content=text, source="web",
                          status=MessageStatus.SENT, display_seq=90))
    claude.db.commit()


@pytest.mark.anyio
async def test_clear_ends_with_its_new_session(claude):  # noqa: F811
    """It has no Stop: SessionStart completes the message and sets the agent to rest."""
    sent(claude, "/clear")
    await claude.hook("UserPromptSubmit", prompt="/clear")
    assert claude.agent().status == AgentStatus.EXECUTING
    await claude.hook("SessionEnd", reason="clear")
    await claude.hook("SessionStart", session=NEW, source="clear")
    assert claude.agent().status == AgentStatus.IDLE
    message = claude.db.get(Message, "web1")
    assert (message.status, message.delivered_at is not None) == (MessageStatus.COMPLETED, True)
    assert claude.chat(MessageRole.SYSTEM)[-1] == "Context cleared. New session."


def ticks(claude):  # noqa: F811
    claude.db.expire_all()
    message = claude.db.get(Message, "web1")
    return bool(message.delivered_at) + bool(message.completed_at)


@pytest.mark.anyio
@pytest.mark.parametrize("command, after_the_turn", [("/review", 2), ("/my-skill all of it", 2), ("/loop 5m look", 1)])
async def test_a_slash_command_gets_its_ticks(claude, command, after_the_turn):  # noqa: F811
    """The page shows a tick for a command that Claude has got and two when it is done.
    There were none: Claude Code's entry for it is skipped, to show the command once."""
    sent(claude, command)
    await claude.hook("UserPromptSubmit", prompt=command)
    await claude.quiet()
    assert ticks(claude) == 0
    name, _, rest = command.partition(" ")
    claude.write(user("u2", f"<command-message>{name[1:]}</command-message>\n<command-name>{name}</command-name>"
                            f"\n<command-args>{rest}</command-args>"), calls("t2"))
    await claude.hook("PreToolUse", tool_name="Read", tool_use_id="t2")
    await until(lambda: ticks(claude) == 1)
    claude.write(says("a2", "Fine."), turn_end("s2"))
    await claude.hook("Stop")
    await until(lambda: claude.pushes)
    await claude.quiet()
    assert ticks(claude) == after_the_turn
    assert claude.db.query(Message).filter(Message.content == command).count() == 1
    await claude.hook("SessionEnd", reason="other")
    assert ticks(claude) == 2


@pytest.mark.anyio
async def test_a_compaction_that_claude_code_refuses(claude, monkeypatch):  # noqa: F811
    """The agent stayed at work, and what the user sent next was not delivered."""
    dispatched = []

    async def dispatch(agent_id, **more):
        dispatched.append(agent_id)
    monkeypatch.setattr(claude.dispatcher, "dispatch_pending_message", dispatch)
    await claude.hook("PreCompact", trigger="manual")
    assert claude.agent().status == AgentStatus.EXECUTING
    claude.write(user("c1", "<command-name>/compact</command-name>"), entry("system", "c2", subtype="local_command", content=(
        "<local-command-stdout>Not enough messages to compact.</local-command-stdout>")))
    await until(lambda: claude.agent().status == AgentStatus.IDLE)
    assert dispatched == [claude.id]


SUMMARY = "This session is being continued from a previous conversation that ran out of context. We did it."


@pytest.mark.anyio
@pytest.mark.parametrize("rewrites", [True, False], ids=["new file", "same file"])
async def test_a_compaction_that_the_user_asked_for(claude, rewrites):  # noqa: F811
    """Older versions of Claude Code write the transcript anew, later ones go on in it."""
    sent(claude, "/compact")
    claude.write(says("a2", "By the way."))
    await claude.hook("PreCompact", trigger="manual")
    assert claude.agent().status == AgentStatus.EXECUTING
    assert claude.db.get(Message, "web1").delivered_at
    boundary = {"type": "system", "uuid": "c1", "subtype": "compact_boundary", "content": "Conversation compacted"}
    summary = {**user("c2", SUMMARY), "isCompactSummary": True}
    claude.write(boundary, summary, mode="w" if rewrites else "a")
    await claude.hook("SessionStart", source="compact")
    await claude.hook("PostCompact", trigger="manual")
    await until(lambda: claude.agent().status == AgentStatus.IDLE)
    assert claude.db.get(Message, "web1").status == MessageStatus.COMPLETED
    assert claude.chat()[:2] == ["Do it", "Done."] and "By the way." in claude.chat()
    system = claude.chat(MessageRole.SYSTEM)
    assert [system.count(text) for text in ("Compacting context...", "Conversation compacted", SUMMARY)] == [1, 1, 1]

    # The chat goes on in the transcript as it is now.
    claude.write(user("u3", "And now?"), says("a3", "Tests."), turn_end("s3"))
    await claude.hook("Stop")
    await until(lambda: claude.pushes)
    assert claude.chat()[-2:] == ["And now?", "Tests."]
    assert claude.pushes == ["Tests."]
