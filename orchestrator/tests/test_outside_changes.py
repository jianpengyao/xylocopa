"""Commands that need the user's consent: the card that shows them, and that
nothing passes without the user's answer. What the safety hook does with that
answer is tested in test_safety_hook.py. And the card that lists edits.
"""

import asyncio
import hashlib
import json
import subprocess
from types import SimpleNamespace

import pytest

import database
import env_file
import main
import outside_changes
import project_programs
from config import PORT
from models import Agent, AgentMode, AgentStatus, Message, Project
from permissions import PermissionManager
from routers import agents as agents_router
from tests.auth_helpers import call, make_auth_db

AGENT = "outside00001"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A project next to runs/, which is listed, and other/, which isn't."""
    for folder in ("proj", "runs/a", "runs/b", "other"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "env").write_text(f"XY_SAFETY_ASK_DIRS={tmp_path}/runs, cluster:/scratch\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(tmp_path / "env"))
    Session, _engine = make_auth_db(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr("routers.hooks.SessionLocal", Session)
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: AGENT)
    monkeypatch.setattr("routers.hooks._is_subprocess_session", lambda *a: False)
    monkeypatch.setattr("display_writer.flush_agent", lambda *a, **k: None)
    monkeypatch.setattr("display_writer.update_after_metadata_change", lambda *a, **k: None)
    monkeypatch.setattr("notify.notify", lambda *a, **k: None)
    monkeypatch.setenv("XY_PERMISSION_TIMEOUT", "20")
    db = Session()
    db.add(Project(name="p", display_name="p", path=str(tmp_path / "proj")))
    db.commit()
    db.add(Agent(id=AGENT, project="p", name="a", mode=AgentMode.AUTO,
                 status=AgentStatus.EXECUTING, skip_permissions=True))
    db.commit()
    pm = PermissionManager()
    monkeypatch.setattr(main.app.state, "permission_manager", pm, raising=False)
    monkeypatch.setattr(main.app.state, "agent_dispatcher", None, raising=False)
    yield SimpleNamespace(path=tmp_path, db=db, pm=pm)
    db.close()


def bash(command, reason="old"):
    return "Bash", {"command": f"# ask user: {reason}\n{command}" if reason else command}


async def post(world, endpoint, event, tool_call, receive=None, **more):
    """What Claude Code or the safety hook sends to one of our endpoints."""
    tool, tool_input = tool_call
    status, _headers, reply = await call("POST", f"/api/hooks/{endpoint}", ip="127.0.0.1", json={
        "hook_event_name": event, "tool_name": tool, "tool_input": tool_input, "cwd": str(world.path / "proj"),
        "tool_use_id": call_id(tool_call), **more})
    assert status == 200
    return reply


def call_id(tool_call):
    return "toolu_" + hashlib.sha256(repr(tool_call).encode()).hexdigest()[:20]


def before_call(world, tool_call):
    """The question of the safety hook."""
    asked = []
    rules = outside_changes._rules()
    assert rules.problem_with(*tool_call, str(world.path / "proj"), asked, str(world.path / "proj")) is None
    assert asked
    return post(world, "agent-outside-change", "PreToolUse", tool_call, changes=asked)


async def after_call(world, tool_call, event="PostToolUse", **more):
    await post(world, "agent-tool-activity", event, tool_call, **more)
    await asyncio.sleep(0.1)  # the card is updated in the background


async def write(world, path, text, **response):
    """An agent's edit, which nobody was asked about."""
    before = path.read_text() if path.exists() else None
    path.write_text(text)
    await after_call(world, ("Write", {"file_path": str(path), "content": text}), tool_response={
        "type": "create" if before is None else "update", "originalFile": before, **response})


async def answer(world, decision):
    """Answer the open card. Returns the card as it was shown."""
    for _ in range(500):
        if world.pm.get_pending(AGENT) and cards(world):
            break
        await asyncio.sleep(0.01)
    request_id = world.pm.get_pending(AGENT)[0]["request_id"]
    card = cards(world)[-1]
    status, _headers, _reply = await call("POST", f"/api/agents/{AGENT}/permission/{request_id}/respond",
                                          ip="127.0.0.1", json={"decision": decision, "tool_name": "Edit"})
    assert (status, card["request_id"]) == (200, request_id)
    return card


def cards(world):
    world.db.expire_all()
    messages = world.db.query(Message).filter(Message.agent_id == AGENT).order_by(Message.created_at).all()
    return [json.loads(m.meta_json)["interactive"][0] for m in messages]


async def ask(world, tool_call, decision):
    """(the reply to the safety hook, the card)"""
    waiting = asyncio.create_task(before_call(world, tool_call))
    card = await answer(world, decision)
    return await waiting, card


def labels(card):
    return [o["label"] for o in card["questions"][0]["options"]]


ALLOWED = {"allow": True}


@pytest.mark.anyio
async def test_deny(world):
    delete = bash(f"rm -rf {world.path}/runs/a && make")
    reply, card = await ask(world, delete, "deny")
    assert reply["allow"] is False and reply["reason"].startswith("The user said no. Nothing was changed.")
    assert card["questions"][0]["header"] == "Delete"
    assert (card["review"]["command"], card["review"]["show_command"]) == (delete[1]["command"], True)
    assert labels(card) == ["Allow", "Deny"]
    assert [(c["answer"], c["selected_index"]) for c in cards(world)] == [("Deny", 1)]


@pytest.mark.anyio
async def test_failed_call(world):
    delete = bash(f"rm -rf {world.path}/runs/a && make")
    await ask(world, delete, "allow")
    await after_call(world, delete, "PostToolUseFailure")
    assert [(c["answer"], c["done"], c["left"]) for c in cards(world)] == [("Allow", False, [f"{world.path}/runs/a"])]


@pytest.mark.anyio
async def test_cleanup(world):
    """The agent goes through its list once more, then the user answers for all of it."""
    runs = world.path / "runs"
    cleanup = bash(f"rm -rf {runs}/a {runs}/b\n# ask user: copies\nssh nas 'rm -rf /x/y'")
    reply = await before_call(world, cleanup)
    assert reply["allow"] is False and cards(world) == []
    assert f"old (2 items in {runs}, 0 files, 0 B)\n  a: 0 files, 0 B, last changed 20" in reply["reason"]
    assert "copies (one item)\n  nas:/x/y: on another machine" in reply["reason"]
    reply, card = await ask(world, cleanup, "allow")
    assert reply == ALLOWED
    assert card["questions"][0]["question"] == "Delete 3 items?"  # nothing to add up
    assert card["questions"][0]["options"][-1]["description"] == "If only some of it should stay, say so in the chat"
    assert [(g["reason"], [t["path"] for t in g["targets"]]) for g in card["review"]["groups"]] == [
        ("old", ["a", "b"]), ("copies", ["nas:/x/y"])]
    (runs / "a").rmdir()
    await after_call(world, cleanup)
    assert [(c["done"], c["left"]) for c in cards(world)] == [(True, [f"{runs}/b"])]


@pytest.mark.anyio
async def test_second_look_is_for_new_items(world):
    runs = world.path / "runs"
    everything = bash(f"rm -rf {runs}/a {runs}/b {runs}/c")
    assert "hasn't seen this list" in (await before_call(world, everything))["reason"]
    # part of it, and with other reasons
    for less in (bash(f"rm -rf {runs}/a {runs}/c", "other"), bash(f"rm -rf {runs}/d")):
        assert (await ask(world, less, "deny"))[0]["reason"].startswith("The user said no.")
    assert "hasn't seen this list" in (await before_call(world, bash(f"rm -rf {runs}/a {runs}/e")))["reason"]


def changed(card):
    return [(f["path"], f["edits"], f["new"], f["diff"]) for f in card["changed"]]


@pytest.mark.anyio
async def test_edits_are_listed(world):
    """A card for each folder, one diff per file, and nobody is asked."""
    runs = world.path / "runs"
    (runs / "a/sub").mkdir()
    (runs / "a/x.md").write_text("one\n")
    await write(world, runs / "a/x.md", "one\ntwo\n")
    [card] = cards(world)
    assert card["questions"] == [{"header": "Edits", "question": f"{runs}/a", "options": []}]
    assert (card["answer"], card["auto_approved"], world.pm.get_pending(AGENT)) == ("Allow", True, [])
    await write(world, runs / "a/x.md", "one\n2\n")
    await write(world, runs / "a/sub/y.md", "new\n")
    await write(world, runs / "notes.md", "1\n")
    first, second = cards(world)
    assert changed(first) == [("sub/y.md", 1, True, ["+new"]), ("x.md", 2, False, ["@@ line 1", " one", "+2"])]
    assert (second["questions"][0]["question"], changed(second)) == (str(runs), [("notes.md", 1, True, ["+1"])])

    # not those in the agent's own project, or in a directory that isn't listed
    for path in ("proj/x.md", "other/x.md"):
        await write(world, world.path / path, "")
    assert len(cards(world)) == 2
    world.pm.clear_agent(AGENT)  # the agent stops. It may be started again
    await write(world, runs / "a/z.md", "")
    assert [len(c["changed"]) for c in cards(world)] == [2, 1, 1]


@pytest.mark.anyio
async def test_edits_at_the_same_time(world):
    await asyncio.gather(*(write(world, world.path / f"runs/a/{i}.md", "") for i in range(5)))
    [card] = cards(world)
    assert len(card["changed"]) == 5


@pytest.mark.anyio
async def test_list_of_edits_stays_short(world):
    a = world.path / "runs/a"
    await write(world, a / "long.md", "y" * 5000 + "\n" + "x\n" * 499)
    await write(world, a / "x.bin", "x", type="update")  # Claude Code didn't send the old text
    await write(world, a / "y.md", "x\n" * 70)
    await write(world, a / "z.md", "x\n" * 70)
    z, y, binary, long = cards(world)[0]["changed"]
    assert (len(z["diff"]), z["cut"], len(y["diff"]), y["cut"]) == (70, 0, 70, 0)
    assert "not text" in binary["note"]
    assert (long["added"], long["diff"], long["cut"]) == (500, [], 500)  # all together it was too much
    edited = world.pm.outside._edited[AGENT][str(a)].changed[str(a / "long.md")]
    assert (len(edited["diff"]), edited["cut"], max(map(len, edited["diff"]))) == (80, 420, 300)


@pytest.mark.anyio
async def test_second_button_of_an_older_page_means_deny(world):
    """It sends "allow_always" for the second option, which is Deny on a delete."""
    reply, _card = await ask(world, bash(f"rm -rf {world.path}/runs/a"), "allow_always")
    assert reply["allow"] is False
    assert cards(world)[0]["answer"] == "Deny"


async def respond(card, decision="allow"):
    status, _headers, _reply = await call("POST", f"/api/agents/{AGENT}/permission/{card['request_id']}/respond",
                                          ip="127.0.0.1", json={"decision": decision})
    return status


@pytest.mark.anyio
async def test_card_comes_after_the_text_that_explains_it(world, monkeypatch):
    """Claude Code writes that text only after it has started the hooks. Before
    that it only notes that the call has begun."""
    tool_call, transcript = bash("rm -rf /x/y"), world.path / "transcript.jsonl"
    transcript.write_text(f'{{"type":"call-started","toolUseId":"{call_id(tool_call)}"}}\n')
    entry = f'{{"message":{{"content":[{{"type":"tool_use","id":"{call_id(tool_call)}"}}]}}}}\n'
    imported = []

    async def drain(agent_id):
        imported.append(transcript.read_text())

    monkeypatch.setattr(main.app.state, "agent_dispatcher", SimpleNamespace(
        _sync_contexts={AGENT: SimpleNamespace(jsonl_path=str(transcript))}, _drain_session_sync=drain,
        _bump_unread_and_notify_interactive=lambda *a: None, wake_sync=lambda *a: None))
    asked = asyncio.create_task(before_call(world, tool_call))
    await asyncio.sleep(0.2)
    assert (imported, cards(world)) == ([], [])
    transcript.write_text(entry)
    await answer(world, "deny")
    assert (await asked)["allow"] is False
    assert imported == [entry]


@pytest.mark.anyio
async def test_no_answer(world, monkeypatch):
    monkeypatch.setenv("XY_PERMISSION_TIMEOUT", "0")
    reply = await before_call(world, bash(f"rm -rf {world.path}/runs/a"))
    assert reply["allow"] is False and reply["reason"].startswith("Permission request timed out. Nothing was changed.")
    [card] = cards(world)
    assert (card["answer"], card["selected_index"]) == ("Timed out", 1)
    assert await respond(card) == 404


@pytest.mark.anyio
async def test_card_works_again_after_a_restart(world):
    """The safety hook connects again and gets the same card."""
    delete = bash(f"rm -rf {world.path}/runs/a {world.path}/runs/b")
    await before_call(world, delete)  # the agent checks its list
    lost = asyncio.create_task(before_call(world, delete))
    await asyncio.sleep(0.1)
    main.app.state.permission_manager = world.pm = PermissionManager()
    assert await respond(cards(world)[0]) == 404
    assert cards(world)[0]["answer"] is None
    assert (await ask(world, delete, "allow"))[0] == ALLOWED
    assert [c["answer"] for c in cards(world)] == ["Allow"]
    lost.cancel()


@pytest.mark.anyio
@pytest.mark.parametrize("ends", ["interrupted", "stopped"])
async def test_card_closes_when_nobody_waits(world, monkeypatch, ends):
    """Interrupted: Claude Code ends the hook, so its connection closes."""
    gone = asyncio.Event()

    async def receive(self):
        await gone.wait()
        return {"type": "http.disconnect"}

    monkeypatch.setattr("starlette.requests.Request.receive", property(lambda self: lambda: receive(self)))
    waiting = asyncio.create_task(before_call(world, bash(f"rm -rf {world.path}/runs/a")))
    await asyncio.sleep(0.1)
    [card] = cards(world)
    gone.set() if ends == "interrupted" else world.pm.clear_agent(AGENT)
    assert (await waiting)["allow"] is False
    assert "doesn't want to proceed" in cards(world)[0]["answer"]
    assert await respond(card) == 404


@pytest.mark.anyio
async def test_session_that_is_not_ours(world, monkeypatch):
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: "")
    reply = await before_call(world, bash(f"rm -rf {world.path}/runs/a"))
    assert reply["allow"] is False and "doesn't manage this session" in reply["reason"]
    assert cards(world) == []


@pytest.mark.anyio
async def test_supervised_agent_gets_one_card(world):
    """The one of the safety hook, also with "Always allow" for the tool."""
    world.db.get(Agent, AGENT).skip_permissions = False
    world.db.commit()
    allow = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}
    assert await post(world, "agent-permission", "PreToolUse", bash(f"rm -rf {world.path}/runs/a")) == allow
    assert cards(world) == []
    world.pm.add_always_allow(AGENT, "Bash")
    reply, _card = await ask(world, bash(f"rm -rf {world.path}/runs/a"), "deny")
    assert reply["allow"] is False
    # anything else is asked about as before
    world.pm.clear_agent(AGENT)
    for command in ("make", "echo '# ask user: x'"):
        waiting = asyncio.create_task(post(world, "agent-permission", "PreToolUse", bash(command, reason=None)))
        assert labels(await answer(world, "allow")) == ["Allow", "Always allow", "Deny"]
        assert await waiting == allow


def test_waiting_cards_survive_the_end_of_a_turn(world):
    """A background subagent can be waiting when the agent's own turn ends."""
    from routers.agents import _dismiss_pending_interactive_cards
    waiting = world.pm.create_request(AGENT, "Bash", {}, "", request_id="waiting")
    for request_id in ("waiting", "stale"):
        world.db.add(Message(agent_id=AGENT, role="AGENT", content="", tool_use_id=f"hookperm-{request_id}", meta_json=(
            json.dumps({"interactive": [{"type": "permission_prompt", "request_id": request_id, "answer": None}]}))))
    world.db.commit()
    _dismiss_pending_interactive_cards(world.db, AGENT)
    assert {c["request_id"]: c["answer"] is None for c in cards(world)} == {"waiting": True, "stale": False}
    world.pm.respond(waiting.id, "deny")  # "Stop" on the page: answers it, then dismisses the cards
    _dismiss_pending_interactive_cards(world.db, AGENT)
    assert None not in [c["answer"] for c in cards(world)]


def test_hook_entry(tmp_path):
    """The hook may ask, and its entry gives it the time to wait."""
    agents_router._write_agent_hooks_config(str(tmp_path))
    settings = json.loads((tmp_path / ".claude/settings.local.json").read_text())
    [entry] = [h for group in settings["hooks"]["PreToolUse"] for h in group["hooks"] if h["type"] == "command"]
    script, ask, url = entry["command"].split(" ")
    assert (ask, url) == ("--ask", f"http://localhost:{PORT}/api/hooks/agent-outside-change")
    assert entry["timeout"] > outside_changes._rules().WAIT_SECONDS + outside_changes._rules().RECONNECTS
    assert project_programs._is_own_hook(entry)
    assert not project_programs._is_own_hook({**entry, "command": f"{script} --ask http://example.com/"})


def test_agents_know_how_to_ask():
    import mcp_server
    assert "`# ask user: why" in mcp_server.server.instructions
    assert len(mcp_server.server.instructions) <= 4096  # Claude Code cuts off the rest


# ---- the review ----

def review(world, tool_call):
    changes = []
    outside_changes._rules().problem_with(*tool_call, str(world.path / "proj"), changes, str(world.path / "proj"))
    return outside_changes.review(tool_call[1]["command"], changes)


def test_review_of_one_delete(world):
    (world.path / "runs/a/x").write_text("x" * 1500)
    (world.path / "runs/a/y").write_text("")
    shown = review(world, bash(f"rm -rf {world.path}/runs/a"))
    assert (shown["title"], shown["show_command"]) == (f"Delete a in {world.path}/runs?", False)
    assert shown["summary"] == f"Delete a in {world.path}/runs (2 files, 1.5 KB)?"
    [group] = shown["groups"]
    assert (group["reason"], group["total"]) == ("old", "")
    assert [(t["path"], t["size"]) for t in group["targets"]] == [(f"{world.path}/runs/a", "2 files, 1.5 KB")]


def test_review_of_a_list(world):
    runs = world.path / "runs"
    for name in ("a/x", "a/y", "b/x"):
        (runs / name).write_text("x" * 1000)
    (runs / "link").symlink_to(runs / "a")
    shown = review(world, bash(f"""rm -rf {runs}/a {runs}/?/x {runs}/link {runs}/none {runs}/$X/y
        # ask user: copies,
        # also at home
        rm -f {world.path}/other/y
        ssh cluster 'rm -rf /scratch/old'
        # ask user: temporary
        ssh cluster 'rm -rf /scratch/tmp/1 /scratch/tmp/2'"""))
    assert shown["title"] == shown["summary"] == "Delete 9 items (more than 4 files, 4.0 KB)?"
    assert shown["show_command"]  # nobody can tell yet what $X is
    old, copies, temporary = shown["groups"]
    assert old["total"] == f"5 items in {runs}, more than 4 files, 4.0 KB"
    assert [(t["path"], t.get("size") or t["note"]) for t in old["targets"]] == [
        ("a", "2 files, 2.0 KB"), ("?/x", "2 files, 2.0 KB"), ("link", "only a link, what it points to stays"),
        ("none", "doesn't exist"), ("$?/y", "depends on what the command finds when it runs")]
    assert (copies["reason"], copies["total"]) == ("copies,\nalso at home", "2 items")
    assert temporary["total"] == "2 items in cluster:/scratch/tmp, on another machine, contents not checked"
    assert temporary["targets"] == [{"path": "1"}, {"path": "2"}]


def test_review_of_a_link(world):
    """`rm -r link` removes the link, `rm -r link/` what it points to."""
    (world.path / "runs/a/x").write_text("x" * 1500)
    link = world.path / "runs/link"
    link.symlink_to("a")
    assert review(world, bash(f"rm -rf {link}"))["groups"][0]["targets"] == [
        {"path": str(link), "note": "only a link, what it points to stays"}]
    [target] = review(world, bash(f"rm -rf {link}/"))["groups"][0]["targets"]
    assert (target["path"], target["size"]) == (f"{world.path}/runs/a", "1 file, 1.5 KB")


def test_long_list(world, monkeypatch):
    monkeypatch.setattr(outside_changes, "_MEASURE_SECONDS", -1)
    [group] = review(world, bash("rm -rf " + " ".join(f"{world.path}/runs/{i}" for i in ["a", *range(300)])))["groups"]
    assert (len(group["targets"]), group["more"]) == (200, 101)
    assert group["total"].startswith("301 items in ")


def test_review_of_other_commands(world, monkeypatch):
    monkeypatch.setattr(outside_changes._rules(), "TEMP_DIRS", ())  # there it could just run
    proj = world.path / "proj"
    git = lambda *args: subprocess.run(["git", "-C", proj, "-c", "user.name=t", "-c", "user.email=t@localhost", *args], check=True)
    (proj / "x").write_text("1")
    git("init", "-q")
    git("add", "x")
    git("commit", "-qm", "x")
    (proj / "x").write_text("2")
    (proj / "new").write_text("")
    shown = review(world, bash(f"git -C {proj} reset --hard"))
    assert (shown["header"], shown["title"]) == ("Needs your OK", "Run git reset --hard?")
    assert shown["groups"][0]["targets"] == [
        {"path": "git reset --hard", "note": f"in {proj}: 1 file with uncommitted changes, 1 untracked"}]
    shown = review(world, bash("sqlite3 app.db 'DROP TABLE users; SELECT 1'"))
    assert (shown["title"], shown["groups"][0]["targets"]) == ("Run DROP TABLE users?", [{"path": "DROP TABLE users", "note": ""}])
    # what it does isn't known: the reason and the command are what there is to show
    shown = review(world, bash("python3 clean.py list.txt"))
    assert (shown["title"], shown["show_command"]) == ("Run this command?", True)
    assert shown["groups"] == [{"reason": "old", "total": "", "targets": [], "more": 0}]
    shown = review(world, bash("rm x\n# ask user: more\npython3 clean.py list.txt"))
    assert shown["title"] == f"Delete x in {proj} and more?"
