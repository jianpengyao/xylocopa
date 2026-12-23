"""Commands that need the user's consent: the card that shows them, and that
nothing passes without the user's answer. What the safety hook does with that
answer is tested in test_safety_hook.py. And the card that lists edits.
"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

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
from tests import background
from tests.auth_helpers import call, make_auth_db

AGENT = "outside00001"


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A project next to runs/, which is listed, and other/, which isn't."""
    for folder in ("proj", "runs/a", "runs/b", "other"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "env").write_text(f"TIDIER_SAFETY_ASK_DIRS={tmp_path}/runs, cluster:/scratch\n")
    monkeypatch.setattr(env_file, "ENV_PATH", str(tmp_path / "env"))
    Session, _engine = make_auth_db(tmp_path)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr("routers.hooks.SessionLocal", Session)
    monkeypatch.setattr("routers.hooks._resolve_agent_for_hook", lambda request, body: AGENT)
    monkeypatch.setattr("routers.hooks._is_subprocess_session", lambda *a: False)
    monkeypatch.setattr("display_writer.flush_agent", lambda *a, **k: None)
    monkeypatch.setattr("display_writer.update_after_metadata_change", lambda *a, **k: None)
    monkeypatch.setattr("notify.notify", lambda *a, **k: None)
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "20")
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


def bash(command, reason="old", **more):
    """`more` tells calls of the same command apart: each has its own id."""
    return "Bash", {"command": f"# ask user: {reason}\n{command}" if reason else command, **more}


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
    await background.finished(lambda coro: coro.__name__ in ("_show_edit", "_show_result"))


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
    return [json.loads(m.meta_json)["interactive"][0] for m in messages if m.meta_json]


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


def state(world):
    return [(c.get("done"), c.get("left")) for c in cards(world)]


@pytest.mark.anyio
async def test_cleanup_goes_on_without_another_card(world):
    """It needs one answer, also if it stops halfway."""
    a, b = world.path / "runs/a", world.path / "runs/b"
    first, again, once_more = (bash(f"rm -rf {a} {b}\nssh cluster 'rm -rf /scratch/x'; make", call=n) for n in range(3))
    await before_call(world, first)
    await ask(world, first, "allow")
    a.rmdir()
    await after_call(world, first, "PostToolUseFailure")
    assert state(world) == [(False, [str(b)])]
    # the same again, then what is left of it
    assert await before_call(world, again) == ALLOWED
    await after_call(world, again, "PostToolUseFailure")
    rest = bash(f"rm -rfv {b} | tail -1; ssh cluster 'rm -rf /scratch/x; ls /scratch | sort'", "still there")
    assert await before_call(world, rest) == ALLOWED
    b.rmdir()
    await after_call(world, rest)
    assert state(world) == [(True, [])]
    # now it is done
    assert (await ask(world, once_more, "deny"))[0]["allow"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("made_again", [True, False])
async def test_answer_ends_with_the_deletion(world, made_again):
    """What is in there later is something else, also if the command itself made the folder again."""
    a = world.path / "runs/a"
    (a / "old").write_text("x")
    delete = bash(f"rm -rf {a}" + (f" && mkdir {a}" if made_again else ""))
    await ask(world, delete, "allow")
    shutil.rmtree(a)
    if made_again:
        a.mkdir()
        (a / "new").write_text("x")
    await after_call(world, delete)
    assert state(world) == [(True, [])]  # not "Still there"
    a.mkdir(exist_ok=True)
    for again in (bash(delete[1]["command"], None, call=2), bash(f"rm -rf {a}", "clean up")):
        assert (await ask(world, again, "deny"))[0]["allow"] is False


@pytest.mark.anyio
async def test_cleanup_goes_on_piece_by_piece(world):
    """A call that succeeds ends the answer for what it deletes, not for the rest."""
    a, b = world.path / "runs/a", world.path / "runs/b"
    first = bash(f"rm -rf {a} {b}")
    await before_call(world, first)
    await ask(world, first, "allow")
    await after_call(world, first, "PostToolUseFailure")
    assert await before_call(world, bash(f"rm -rf {b}")) == ALLOWED
    b.rmdir()
    await after_call(world, bash(f"rm -rf {b}"))
    assert state(world) == [(True, [str(a)])]
    b.mkdir()
    assert (await ask(world, bash(f"rm -rf {b}", call=2), "deny"))[0]["allow"] is False
    assert await before_call(world, bash(f"rm -rf {a}")) == ALLOWED
    # the whole command can run again as long as there is nothing new at b
    b.rmdir()
    assert await before_call(world, bash(first[1]["command"], None, call=2)) == ALLOWED
    # it says that it is done, as with an `ls` after it, but a is still there: the user sees that, and it can go on
    await after_call(world, bash(first[1]["command"], None, call=2))
    assert state(world)[0] == (True, [str(a)])
    assert await before_call(world, bash(f"rm -rf {a}", call=2)) == ALLOWED
    a.rmdir()
    await after_call(world, bash(f"rm -rf {a}", call=2))
    a.mkdir()
    assert (await ask(world, bash(f"rm -rf {a}", call=3), "deny"))[0]["allow"] is False


@pytest.mark.anyio
async def test_a_deletion_ends_every_answer_for_it(world):
    a, b = world.path / "runs/a", world.path / "runs/b"
    both, one = bash(f"rm -rf {a} {b}"), bash(f"rm -rf {a}; make")
    await before_call(world, both)
    await ask(world, both, "allow")
    await after_call(world, both, "PostToolUseFailure")
    await ask(world, one, "allow")
    a.rmdir()
    await after_call(world, one)
    a.mkdir()
    assert (await ask(world, bash(f"rm -rf {a}"), "deny"))[0]["allow"] is False
    assert await before_call(world, bash(f"rm -rf {b}")) == ALLOWED


@pytest.mark.anyio
async def test_what_is_out_of_sight_goes_with_the_rest(world):
    """Nobody can look on another machine, so after a success it is done, unless something is left here."""
    a, there = world.path / "runs/a", "ssh cluster 'rm -rf /scratch/x'"
    both = bash(f"rm -rf {a}; {there}; echo done")
    await before_call(world, both)
    await ask(world, both, "allow")
    await after_call(world, both)
    assert state(world) == [(True, [str(a)])]
    for call in (2, 3):
        again = bash(both[1]["command"], None, call=call)
        assert await before_call(world, again) == ALLOWED
        if call == 3:
            a.rmdir()
        await after_call(world, again)
    assert state(world) == [(True, [])]
    assert (await ask(world, bash(there), "deny"))[0]["allow"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("decision", ["allow", "deny"])
async def test_find_in_the_same_folder(world, decision):
    """Both are `a/{}`, but they delete different files."""
    tmp, log = (bash(f"find {world.path}/runs/a -name '*.{kind}' -delete") for kind in ("tmp", "log"))
    await ask(world, tmp, "allow")
    await after_call(world, tmp, "PostToolUseFailure")
    await ask(world, log, decision)
    if decision == "allow":
        await after_call(world, log)
    again = bash(tmp[1]["command"], None, call=2)
    assert await before_call(world, again) == ALLOWED
    await after_call(world, again)
    assert (await ask(world, bash(tmp[1]["command"], None, call=3), "deny"))[0]["allow"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("rest", ["python3 prune.py", "find {b} -name '*.log' -delete"])
async def test_an_answer_is_over_when_nothing_is_left(world, rest):
    """What else the command does would hit something new now."""
    a = world.path / "runs/a"
    first = bash(f"rm -rf {a}; {rest.format(b=world.path / 'runs/b')}; ls")
    if "find" in rest:
        await before_call(world, first)  # the agent checks its list
    await ask(world, first, "allow")
    await after_call(world, first)
    assert state(world) == [(True, [str(a)])]
    again = bash(first[1]["command"], None, call=2)
    if "python3" not in rest:
        assert await before_call(world, again) == ALLOWED
        await after_call(world, again)
    assert await before_call(world, bash(f"rm -rf {a}")) == ALLOWED
    a.rmdir()
    await after_call(world, bash(f"rm -rf {a}"))
    assert state(world) == [(True, [])]
    assert (await ask(world, bash(first[1]["command"], None, call=3), "deny"))[0]["allow"] is False


@pytest.mark.anyio
async def test_patterns_that_only_the_shell_knows(world):
    """`glob` finds nothing for these, but that doesn't mean that nothing is there."""
    runs = world.path / "runs"
    for number, pattern in enumerate(["ckpt_{1..2}", "ckpt_[[:digit:]]", "ckpt_[^a]", "ckpt_{1..2}/x*"]):
        for folder in ("ckpt_1", "ckpt_2"):
            (runs / folder).mkdir()
            (runs / folder / "x").write_text("")
        delete = bash(f"rm -rf {runs}/{pattern}", call=number)
        _reply, card = await ask(world, delete, "allow")
        assert listed(card["review"]) == [(f"{runs}/{pattern}", "depends on what the command finds when it runs")]
        assert card["review"]["show_command"]
        subprocess.run(["bash", "-c", delete[1]["command"]], check=True)
        await after_call(world, delete)
        for folder in ("ckpt_1", "ckpt_2"):
            (runs / folder).mkdir(exist_ok=True)
        assert (await ask(world, bash(delete[1]["command"], None, call=number + 10), "deny"))[0]["allow"] is False
        shutil.rmtree(runs / "ckpt_1")
        shutil.rmtree(runs / "ckpt_2")


@pytest.mark.anyio
async def test_an_emptied_link_is_done(world):
    """The link stays, so that it is there says nothing."""
    runs, other = world.path / "runs", world.path / "other"
    (runs / "latest").symlink_to(other)
    (other / "x").write_text("")
    first = bash(f"rm -rf {runs}/latest/ {runs}/b; ls")
    await before_call(world, first)
    await ask(world, first, "allow")
    (other / "x").unlink()
    await after_call(world, first)
    assert state(world) == [(True, [f"{runs}/b"])]
    again = bash(first[1]["command"], None, call=2)
    assert await before_call(world, again) == ALLOWED
    await after_call(world, again, "PostToolUseFailure")
    (other / "new").write_text("")
    assert (await ask(world, bash(first[1]["command"], None, call=3), "deny"))[0]["allow"] is False


@pytest.mark.anyio
async def test_a_failed_call_ends_the_answer_for_what_is_gone(world):
    a, b = world.path / "runs/a", world.path / "runs/b"
    first = bash(f"rm -rf {a} {b}")
    await before_call(world, first)
    await ask(world, first, "allow")
    a.rmdir()
    await after_call(world, first, "PostToolUseFailure")
    assert await before_call(world, bash(first[1]["command"], None, call=2)) == ALLOWED
    a.mkdir()
    assert (await ask(world, bash(f"rm -rf {a}"), "deny"))[0]["allow"] is False
    assert await before_call(world, bash(f"rm -rf {b}")) == ALLOWED


@pytest.mark.anyio
async def test_quoted_brackets_are_another_folder(world):
    runs = world.path / "runs"
    for folder in ("run[1]", "run1"):
        (runs / folder).mkdir()
    first = bash(f"rm -rf '{runs}/run[1]'")
    await ask(world, first, "allow")
    await after_call(world, first, "PostToolUseFailure")
    assert (await ask(world, bash(f"rm -rf {runs}/run[1]"), "deny"))[0]["allow"] is False
    assert await before_call(world, bash(first[1]["command"], None, call=2)) == ALLOWED


def test_what_was_there_before_is_left_over(world, monkeypatch):
    """What was made later isn't. If the file system can't tell when, it counts as left over."""
    a, now = world.path / "runs/a", time.time()
    changes = [outside_changes._rules().Change("delete", str(a), "", "old")]
    (a / "x").write_text("")
    assert outside_changes.still_there(changes, now + 1) == [str(a)]  # partly deleted, with a new date
    assert outside_changes.still_there(changes, now - 60) == []
    run = subprocess.run
    for output in ("0.000000000\n", "", "?\n"):
        with monkeypatch.context() as patch:
            patch.setattr(outside_changes.subprocess, "run", lambda *args, **more: run(["printf", output], **more))
            assert outside_changes.still_there(changes, now - 60) == [str(a)]


@pytest.mark.anyio
async def test_a_delete_in_a_container(world):
    """Only the command says in which one, so the card opens it, and only the same command goes on."""
    rest = f"rm -rf {world.path}/runs/a"
    delete = bash(f"docker exec db1 rm -rf /var/lib/x; {rest}")
    await before_call(world, delete)
    _reply, card = await ask(world, delete, "allow")
    assert card["review"]["show_command"]
    await after_call(world, delete, "PostToolUseFailure")
    assert await before_call(world, bash(rest)) == ALLOWED
    again = bash(delete[1]["command"], None, call=2)
    assert await before_call(world, again) == ALLOWED
    (world.path / "runs/a").rmdir()
    await after_call(world, again)
    for command in ("docker exec db1 rm -rf /var/lib/x", "docker exec db2 rm -rf /var/lib/x", delete[1]["command"]):
        assert (await ask(world, bash(command, call=2), "deny"))[0]["allow"] is False
    shown = review(world, bash("ssh me@nas docker exec db1 rm -rf /var/lib/x"))
    assert (shown["title"], shown["show_command"]) == ("Delete x in nas docker:/var/lib?", True)
    assert not review(world, bash("ssh me@nas rm -rf /var/lib/x"))["show_command"]


@pytest.mark.anyio
async def test_what_an_answer_does_not_cover(world, monkeypatch):
    runs, proj = world.path / "runs", world.path / "proj"
    monkeypatch.setattr(outside_changes._rules(), "TEMP_DIRS", ())  # there the reset could just run
    delete = f"find {runs}/b -name '*.pt' -delete"
    other_effect = [f"rm -rf {runs}/a {runs}/$X/y", f"git -C {proj} reset --hard", "python3 clean.py"]
    await before_call(world, bash(other_effect[0]))  # the agent checks its list
    for command in [delete, *other_effect]:
        await ask(world, bash(command), "allow")
    assert await before_call(world, bash(delete, call=2)) == ALLOWED
    others = [
        *other_effect,  # it may have one this time
        f"rm -rf {runs}/$X/y",
        f"find {runs}/b -delete",
        f"rm -rf {runs}/a/x",
        f"rm -rf {runs}/b",
        f"ssh cluster 'rm -rf {runs}/a'",
        f"mv {runs}/b {runs}/a; rm -rf {runs}/a",
        f"rm -rf {runs}/a\n# ask user: more\npython3 clean.py",
    ]
    for command in others:
        assert (await ask(world, bash(command, call=2), "deny"))[0]["allow"] is False, command
    again = bash(f"rm -rf {runs}/a")
    assert await before_call(world, again) == ALLOWED
    # an agent without Auto asks about every call
    world.db.get(Agent, AGENT).skip_permissions = False
    world.db.commit()
    assert (await ask(world, again, "deny"))[0]["allow"] is False
    world.db.get(Agent, AGENT).skip_permissions = True
    world.db.commit()
    # not forever, and not for the next session
    later = bash(f"rm -rf {runs}/a", "a day later")
    with monkeypatch.context() as patch:
        patch.setattr(outside_changes.time, "time", lambda now=outside_changes.time.time: now() + 86_400)
        assert (await ask(world, later, "deny"))[0]["allow"] is False
    world.pm.clear_agent(AGENT)
    assert (await ask(world, bash(f"rm -rf {runs}/a", "new session"), "deny"))[0]["allow"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("decision", ["deny", "no answer"])
async def test_the_latest_answer_counts(world, monkeypatch, decision):
    """An earlier one no longer holds for the paths on a card that the user has denied."""
    runs = world.path / "runs"
    for command in (f"rm -rf {runs}/a {runs}/b", f"rm -rf {runs}/b {runs}/c"):  # the agent checks its lists
        await before_call(world, bash(command))
    await ask(world, bash(f"rm -rf {runs}/a {runs}/b"), "allow")
    await after_call(world, bash(f"rm -rf {runs}/a {runs}/b"), "PostToolUseFailure")
    if decision == "deny":
        assert (await ask(world, bash(f"rm -rf {runs}/b {runs}/c"), "deny"))[0]["allow"] is False
    else:
        with monkeypatch.context() as patch:
            patch.setenv("TIDIER_PERMISSION_TIMEOUT", "0")
            assert (await before_call(world, bash(f"rm -rf {runs}/b {runs}/c")))["allow"] is False
    assert await before_call(world, bash(f"rm -rf {runs}/a")) == ALLOWED
    for command in (f"rm -rf {runs}/b", f"rm -rf {runs}/a {runs}/b"):
        assert (await ask(world, bash(command, call=2), "deny"))[0]["allow"] is False
    # and a new yes counts more than that no
    await ask(world, bash(f"rm -rf {runs}/b", call=3), "allow")
    assert await before_call(world, bash(f"rm -rf {runs}/b", call=4)) == ALLOWED


async def press_stop(world, monkeypatch):
    monkeypatch.setattr("agent_dispatcher.verify_tmux_pane", lambda pane: True)
    monkeypatch.setattr("agent_dispatcher.send_tmux_keys", lambda *a, **k: True)
    world.db.get(Agent, AGENT).tmux_pane = "%1"
    world.db.commit()
    status, _headers, _reply = await call("POST", f"/api/agents/{AGENT}/escape", ip="127.0.0.1")
    assert status == 200


async def interrupt_in_the_terminal(world, monkeypatch):
    """No hook tells about it, but Claude Code notes it in the transcript."""
    from sync_engine import SyncContext, sync_import_new_turns
    monkeypatch.setattr("sync_engine.SessionLocal", database.SessionLocal)
    transcript = world.path / "s1.jsonl"
    transcript.write_text(json.dumps({
        "type": "user", "uuid": "u1", "sessionId": "s1", "timestamp": "2026-12-22T08:29:28.554Z", "message": {
            "role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}}) + "\n")
    ad = MagicMock(_emit=lambda message: message.close(), dispatch_pending_message=AsyncMock())
    await sync_import_new_turns(ad, SyncContext(
        agent_id=AGENT, session_id="s1", project_path=str(world.path), worktree=None, jsonl_path=str(transcript)))


@pytest.mark.anyio
@pytest.mark.parametrize("interrupt", [press_stop, interrupt_in_the_terminal])
async def test_interrupted_agent_asks_again(world, monkeypatch, interrupt):
    """The user may have noticed a mistake."""
    delete = f"rm -rf {world.path}/runs/a"
    await ask(world, bash(delete), "allow")
    await interrupt(world, monkeypatch)
    assert (await ask(world, bash(delete, call=2), "deny"))[0]["allow"] is False


@pytest.mark.anyio
async def test_long_cleanup_goes_on_in_the_background(world):
    """Claude Code moves a command there after its timeout. How it ends isn't known here."""
    delete = f"rm -rf {world.path}/runs/a"
    await ask(world, bash(delete), "allow")
    await after_call(world, bash(delete), tool_response={"backgroundTaskId": "b1", "timedOutAfterMs": 120000})
    assert state(world) == [(None, None)]
    assert await before_call(world, bash(delete, call=2)) == ALLOWED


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
    monkeypatch.setenv("TIDIER_PERMISSION_TIMEOUT", "0")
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
    await background.until(lambda: cards(world))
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
    await background.until(lambda: cards(world))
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


@pytest.mark.anyio
async def test_no_on_the_card_allows_nothing_later(world):
    """Claude Code can ask about a call once more, and names only the tool. A call
    that the user had denied counted as allowed until the agent ended."""
    world.db.get(Agent, AGENT).skip_permissions = False
    world.db.commit()
    for decision, asked_again in (("deny", True), ("allow", False)):
        delete = bash(f"rm -rf {world.path}/runs/a", try_=decision)
        await post(world, "agent-permission", "PreToolUse", delete)
        reply, _card = await ask(world, delete, decision)
        assert reply["allow"] is (decision == "allow")
        waiting = asyncio.create_task(post(world, "agent-permission-request", "PermissionRequest", bash("make")))
        if asked_again:
            assert labels(await answer(world, "deny")) == ["Allow", "Always allow", "Deny"]
        assert (await waiting)["hookSpecificOutput"]["decision"]["behavior"] == decision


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


def listed(shown):
    return [(t["path"], t.get("size") or t["note"]) for group in shown["groups"] for t in group["targets"]]


def test_review_of_links_that_a_glob_finds(world):
    """`rm -r x*/` empties the folders behind the links, so these are what the card names."""
    runs, other = world.path / "runs", world.path / "other"
    (other / "x").write_text("x" * 1500)
    (runs / "old_1").symlink_to(other)
    shown = review(world, bash(f"rm -rf {runs}/old_*/"))
    assert (shown["title"], shown["summary"]) == (f"Delete other in {world.path}?", f"Delete other in {world.path} (1 file, 1.5 KB)?")
    assert listed(shown) == [(str(other), "1 file, 1.5 KB")]
    assert listed(review(world, bash(f"rm -rf {runs}/old_*"))) == [(f"{runs}/old_*", "only a link, what it points to stays")]
    # together with a real folder, and each only once
    (runs / "old_2").mkdir()
    (runs / "old_2/x").write_text("x" * 100)
    (runs / "old_3").symlink_to(other)
    shown = review(world, bash(f"rm -rf {runs}/old_*/ {runs}/old_1/ {other}; make"))
    assert shown["title"] == f"Delete 2 items in {world.path} (2 files, 1.6 KB)?"
    assert [(path.rpartition("/")[2], size) for path, size in listed(shown)] == [("old_*", "1 file, 100 B"), ("other", "1 file, 1.5 KB")]
    assert shown["show_command"]


@pytest.mark.parametrize("target", ["link/", "lin*/", "link*/"])
def test_an_emptied_link_leaves_nothing(world, target):
    """The link and the folder behind it stay, as they should."""
    runs, other = world.path / "runs", world.path / "other"
    (runs / "link").symlink_to(other)
    (other / "x").write_text("")
    changes = []
    assert not outside_changes._rules().problem_with(*bash(f"rm -rf {runs}/{target}"), str(world.path), changes)
    assert len(outside_changes.still_there(changes, time.time() + 1)) == 1
    (other / "x").unlink()
    assert outside_changes.still_there(changes, time.time() + 1) == []
    (runs / "link").unlink()  # as in `rm -rf link/ && rm link`
    assert outside_changes.still_there(changes, time.time() + 1) == []


def test_a_link_beside_what_it_points_to(world):
    """`latest -> run2`: a glob finds both, but it is one folder."""
    exp = world.path / "runs/exp"
    for name, size in (("run1/x", 100), ("run2/deep/x", 1500)):
        (exp / name).parent.mkdir(parents=True)
        (exp / name).write_text("x" * size)
    for link, target in (("latest", "run2"), ("part", "run2/deep")):
        (exp / link).symlink_to(target)
    shown = review(world, bash(f"rm -rf {exp}/*/"))
    assert listed(shown) == [(f"{exp}/*", "2 files, 1.6 KB")]
    assert shown["title"] == f"Delete * in {exp}?"


def test_review_of_names_with_brackets(world):
    """Quoted, they aren't a pattern."""
    runs = world.path / "runs"
    for folder, size in (("run[1]", 1500), ("run1", 100)):
        (runs / folder).mkdir()
        (runs / folder / "ckpt_1").write_text("x" * size)
    for command, size in ((f"rm -rf '{runs}/run[1]'/ckpt_*", "1.5 KB"), (f"rm -rf '{runs}/run[1]'", "1.5 KB"),
                          (f"rm -rf {runs}/run[1]/ckpt_*", "100 B"), (f"rm -rf {runs}/run[1]", "100 B")):
        changes = []
        assert not outside_changes._rules().problem_with(*bash(command), str(world.path), changes)
        shown = outside_changes.review(command, changes)
        assert [found[1] for found in listed(shown)] == [f"1 file, {size}"], command
        assert outside_changes.still_there(changes, time.time() + 1) == [listed(shown)[0][0]]
        assert "run[1]" in shown["title"]
    shutil.rmtree(runs / "run1")
    assert listed(review(world, bash(f"rm -rf {runs}/run[1]"))) == [(f"{runs}/run[1]", "1 file, 1.5 KB")]  # as in the shell


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_review_of_what_can_not_be_read(world):
    """`sudo rm` can delete it, so it isn't shown as empty or missing."""
    runs = world.path / "runs"
    (runs / "a/locked").mkdir()
    (runs / "a/locked/x").write_text("x" * 5000)
    (runs / "b/x").write_text("x" * 100)
    (runs / "a/locked").chmod(0)
    try:
        for target, what in (("a/locked", "can't be read"), ("a", "can't be read"), ("a/locked/x", "can't be read"),
                             ("a/locked/x/y", "can't be read"), ("a/locked/*", "can't be read"),
                             ("[ab]", "more than 1 file, 100 B"),
                             ("b/x/y", "doesn't exist"), ("a/none", "doesn't exist"), ("a/n*", "doesn't exist")):
            assert listed(review(world, bash(f"sudo rm -rf {runs}/{target}"))) == [(f"{runs}/{target}", what)]
        shown = review(world, bash(f"sudo rm -rf {runs}/a {runs}/b"))
        assert shown["title"] == f"Delete 2 items in {runs} (more than 1 file, 100 B)?"
    finally:
        (runs / "a/locked").chmod(0o700)


def test_what_is_gone_in_the_meantime_does_not_count(world):
    found = outside_changes._count([f"{world.path}/runs/a", f"{world.path}/runs/gone"], time.monotonic() + 9)
    assert (found.numbers(), found.note) == ("0 files, 0 B", "")


def test_command_is_shown_if_the_list_does_not_tell_everything(world):
    delete = f"rm -rfv {world.path}/runs/a"
    assert not review(world, bash(f"{delete} | tail -1 && find {world.path}/runs -type f | sort && du -sh ."))["show_command"]
    assert review(world, bash(f"{delete} && python3 x.py"))["show_command"]


@pytest.mark.parametrize("program, shown", [
    ("truncate -s 0", True), ("shred -u", True), ("sudo truncate -s 0", True), ("grep -l x", False)])
def test_command_is_shown_if_find_runs_something_else(world, program, shown):
    command = f"rm -rf {world.path}/runs/a; find {world.path}/runs/b -name '*.log' -exec {program} {{}} +"
    assert review(world, bash(command))["show_command"] == shown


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


def test_review_does_not_lock_the_repository(world, monkeypatch):
    """`git status` holds .git/index.lock while it looks, and leaves it there if it is ended."""
    monkeypatch.setattr(outside_changes._rules(), "TEMP_DIRS", ())
    proj = world.path / "proj"
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    (proj / "x").write_text("1")
    subprocess.run(["git", "add", "x"], cwd=proj, check=True)
    os.utime(proj / "x", (1, 1))  # it would write the new date into the index
    before = (proj / ".git/index").read_bytes()
    assert "1 file with uncommitted changes" in review(world, bash("git reset --hard"))["groups"][0]["targets"][0]["note"]
    assert (proj / ".git/index").read_bytes() == before
