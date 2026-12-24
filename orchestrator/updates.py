"""New versions: the server looks for them once a day, and installs them by itself if the
user has switched that on.

releases.py asks GitHub. tools/update.py does the work, in a process of its own because the
server has to stop for it, and writes into data/update.json how it goes. updater.py starts it.
"""

import asyncio
import itertools
import json
import logging
import time
from datetime import datetime

import config
import releases
import updater
from auth import get_config, set_config
from database import SessionLocal
from models import Agent, AgentStatus

logger = logging.getLogger("orchestrator.updates")

RUNNING = releases.installed()

MINUTE, HOUR, DAY = 60, 3600, 86400
UNUSED = 10 * MINUTE   # nobody has tapped anything for so long
PATIENCE = 3 * DAY     # then it doesn't wait for agents any more
_SEEN, _AUTO = "updates_seen", "updates_auto"  # in the table system_config

_last_used = time.monotonic()


def used() -> None:
    """Somebody has the app in front of them."""
    global _last_used
    _last_used = time.monotonic()


# ---- What there is ----

def _seen() -> dict:
    with SessionLocal() as db:
        return json.loads(get_config(db, _SEEN) or "{}")


def look() -> None:
    """Asks GitHub, and keeps the answer: after a restart the page has it at once."""
    seen, now = _seen(), time.time()
    try:
        seen = {"at": now, "tried": now, "error": "", "releases": releases.newer(RUNNING)}
    except releases.NoAnswer as e:
        logger.warning("GitHub doesn't say if there is a new version: %s", e)
        seen |= {"tried": now, "error": str(e)}
    with SessionLocal() as db:
        set_config(db, _SEEN, json.dumps(seen))


def by_itself() -> float:
    """Since when it installs new versions by itself. 0: it doesn't."""
    with SessionLocal() as db:
        return config.UPDATES and float(get_config(db, _AUTO) or 0)


def set_by_itself(enabled: bool) -> None:
    with SessionLocal() as db:
        set_config(db, _AUTO, str(time.time()) if enabled else "")


def last_run() -> dict | None:
    """How the last update went, or how far this one is."""
    working, run = updater.at_work(), updater.read("data", "update.json")
    if working and run.get("state") != "working":  # started in a terminal, and still asking GitHub
        return {"state": "working", "version": "", "step": "", "why": ""}
    if run.get("state") == "working" and not working:
        return {**run, "state": "failed", "step": "", "why": "It was broken off in the middle."}
    return run or None


def is_big(version: str) -> bool:
    """From 1.x to 2.0: that can ask for more than an update, so it waits for the user."""
    return releases.number(version)[0] != releases.number(RUNNING)[0]


def status() -> dict:
    seen = _seen()
    return {
        "version": RUNNING,
        "releases": [{**r, "big": is_big(r["version"])} for r in seen.get("releases", [])
                     if releases.number(r["version"]) > releases.number(RUNNING)],
        "looked_at": seen.get("at"),
        "error": seen.get("error", ""),
        "auto": bool(by_itself()),
        "off": not config.UPDATES,
        "run": last_run(),
    }


# ---- Installing ----

def _within(span: float, at: float) -> bool:
    """Less than so long ago. No if the clock was put back since then."""
    return 0 <= time.time() - at < span


def quiet(waited: float) -> bool:
    """A good moment to restart. Agents go on working meanwhile, so when they never rest, it
    doesn't wait for them forever. But one that starts still needs this server."""
    if time.monotonic() - _last_used < UNUSED:
        return False
    with SessionLocal() as db:
        there = {status for (status,) in db.query(Agent.status).distinct()}
    return AgentStatus.STARTING not in there and (AgentStatus.EXECUTING not in there or waited > PATIENCE)


def next_step(since: float) -> tuple[str, str] | None:
    """What an update by itself does next: (command, version)."""
    run = last_run() or {}
    if run.get("state") == "working":
        return None
    for release in status()["releases"]:
        version = release["version"]
        if release["big"]:
            continue
        if time.time() - datetime.fromisoformat(release["date"]).timestamp() < DAY:
            continue  # a bad one is taken back by then
        if version in run.get("bad", []):
            continue  # it didn't start here
        if (run.get("version"), run.get("state")) == (version, "failed") and _within(DAY, run["at"]):
            return None
        ready = updater.read(".update", "ready.json")
        if (releases.number(ready.get("version")) or ()) < releases.number(version):
            return "prepare", version
        return ("run", version) if quiet(time.time() - max(since, ready["at"])) else None
    return None


def tick() -> None:
    if not config.UPDATES:
        return
    seen = _seen()
    if not _within(HOUR if seen.get("error") else DAY, seen.get("tried", 0)):
        look()
    if (since := by_itself()) and (step := next_step(since)):
        logger.info("Update by itself: %s %s", *step)
        updater.start(step[0], "itself", step[1])


async def run_loop() -> None:
    # The start has enough to do before the first look.
    for pause, job in itertools.chain([(5, updater.arrived), (MINUTE, tick)], itertools.repeat((10 * MINUTE, tick))):
        await asyncio.sleep(pause)
        try:
            await asyncio.to_thread(job)
        except Exception:
            logger.exception("Looking for a new version failed")
