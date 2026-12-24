"""What `./tidier move` has done so far, on disk, so that it can go on or go back.

<Tidier>/.move/journal.json   the move that is under way or done
<Tidier>/.move/projects.json  the same for the projects folder and its new name
<Tidier>/.move/<time>/        its log, the snapshot of the database, saved files

After a crash each step looks at the real state (Step.done), not at what the
journal says about it. The journal says which steps have begun, for the way back.
"""

import fcntl
import json
import os
import time

RUNNING, MOVED, GOING_BACK, BACK = "running", "moved", "going back", "back"


class Busy(Exception):
    pass


def write(path: str, text: str, mode: int = 0o600):
    """Replace a file in one go: after a power cut it is the old or the new one."""
    temporary = f"{path}.move-tmp"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        os.fchmod(fd, mode)
        f.write(text)
        f.flush()
        os.fsync(fd)
    os.replace(temporary, path)
    sync_folder(os.path.dirname(path))


def sync_folder(path: str):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Journal:
    def __init__(self, new: str, name: str = "journal.json"):
        self.base = os.path.join(new, ".move")
        self.path = os.path.join(self.base, name)
        self.data: dict = {}
        self._lock = None

    def load(self) -> dict:
        """Only reads. {} if no move has begun."""
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        return self.data

    @property
    def state(self) -> str | None:
        return self.data.get("state")

    @property
    def folder(self) -> str:
        return os.path.join(self.base, self.data["stamp"])

    def lock(self):
        os.makedirs(self.base, mode=0o700, exist_ok=True)
        # Python doesn't hand it on to the programs that it starts.
        self._lock = open(os.path.join(self.base, "lock"), "w")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy("Another ./tidier move is still at work. Wait until it has finished.") from None

    def begin(self, **facts):
        stamp = start = time.strftime("%Y-%m-%d_%H%M%S")
        number = 1
        while os.path.exists(os.path.join(self.base, stamp)):
            number += 1
            stamp = f"{start}-{number}"
        self.data = {"stamp": stamp, "state": RUNNING, "steps": {}, **facts}
        os.makedirs(self.folder, mode=0o700)
        self.save()

    def save(self):
        write(self.path, json.dumps(self.data, indent=2))

    def set(self, **facts):
        self.data.update(facts)
        self.save()

    def step(self, name: str, state: str):
        self.data["steps"][name] = state
        if state != "begun" and self.data.get("on its way", [None])[0] == name:
            del self.data["on its way"]  # see steps.Move
        self.save()

    def finish_back(self):
        """The journal goes to its folder: the next run begins from the start."""
        self.set(state=BACK)
        os.replace(self.path, os.path.join(self.folder, "journal.json"))


def forward(ctx, steps):
    journal = ctx.journal
    for step in steps:
        if not step.done(ctx):
            ctx.log(f"  {step.text}")
            journal.step(step.name, "begun")
            try:
                step.do(ctx)
                if not step.done(ctx):
                    raise RuntimeError("it is still not done")
            except Exception as e:
                if not step.soft:
                    raise
                ctx.log(f"    That didn't work: {e}. The rest goes on.")
                ctx.troubles.append(f"{step.text}: {e}")
                continue
        journal.step(step.name, "done")
    journal.set(state=MOVED)


def backward(ctx, steps):
    """All of it once more if it was broken off: Tidier may have been started since."""
    journal = ctx.journal
    journal.set(state=GOING_BACK)
    for step in reversed(steps):
        if step.name in journal.data["steps"]:
            ctx.log(f"  Back: {step.text}")
            step.undo(ctx)
            journal.step(step.name, "undone")
    journal.finish_back()
