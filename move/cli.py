"""./tidier move check | run | back | projects | remove-old

Takes over the data of the app under its former name, Xylocopa, and can go back.
Only the standard library, and nothing of Tidier's Python packages: this has to
work with any python3 from 3.10 on, also when an installation is broken.
"""

import sys

sys.dont_write_bytecode = True  # check only reads

import contextlib  # noqa: E402
import os  # noqa: E402
import signal  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)  # python3 -I leaves it out

import journal  # noqa: E402
import look  # noqa: E402
import steps  # noqa: E402
from convert import NOW, OLD  # noqa: E402

ROOT = os.path.dirname(HERE)
USAGE = f"""Usage: ./tidier move <command>

  check       Shows what would happen. Only reads.
  run         Moves your data from {OLD.name} to {NOW.name}, and starts {NOW.name} with it.
              Your agents go on working. {OLD.name} stays installed, stopped.
  back        Undoes that and starts {OLD.name} again. What you did meanwhile stays.
  projects    Later: gives the folder with your projects the new name, too.
  remove-old  Later, when all is well: puts the old folder into the trash.

  --yes       Don't ask before run and back
  --from DIR  Where {OLD.name} is, if it isn't found by itself"""


def inside_agent(env) -> bool:
    return any(env.get(name) for name in ("CLAUDECODE", *(b.var("AGENT_ID") for b in look.convert.brand.ALL)))


def ask(question: str, options: list) -> bool:
    if "--yes" in options:
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def refuse(*sentences) -> int:
    for sentence in sentences:
        print(sentence, file=sys.stderr)
    return 1


class Log:
    """To the terminal and into the journal's folder. The terminal may be gone."""

    def __init__(self, ctx):
        self.path = os.path.join(ctx.journal.folder, "log.txt")

    def __call__(self, text: str):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f"{text}\n")
        try:
            print(text, flush=True)
        except OSError:
            pass


def check(ctx) -> int:
    state = ctx.journal.load().get("state")
    if state == journal.MOVED:
        print(f"Your data has moved to {ctx.new}.", "./tidier move back undoes that." if steps.old_is_there(ctx)
              else f"{ctx.old} is gone, so there is nothing left to do.")
        return 0
    if state:
        return refuse(half_done(state))
    report = look.report(ctx)
    return show(report["facts"], report["blockers"] + steps.obstacles(ctx), steps.STEPS, "./tidier move run")


def show(facts: list, blockers: list, the_steps: list, command: str) -> int:
    """What a command would do. Changes nothing."""
    for fact in facts:
        print(fact)
    print(f"\nWhat {command} would do:")
    for number, step in enumerate(the_steps, 1):
        print(f"  {number:2}. {step.text}")
    if blockers:
        print("\nWhat stands in the way:")
        for blocker in blockers:
            print(f"  - {blocker}")
        return 1
    print("\nNothing stands in the way. Nothing was changed.")
    return 0


def half_done(state: str) -> str:
    if state == journal.RUNNING:
        return "A move was broken off in the middle. ./tidier move run finishes it, ./tidier move back undoes it."
    return "A way back was broken off in the middle. ./tidier move back finishes it."


def run(ctx, options) -> int:
    ctx.journal.lock()
    state = ctx.journal.load().get("state")
    if state == journal.MOVED:
        return refuse(f"Your data has already moved to {ctx.new}.")
    if state == journal.GOING_BACK:
        return refuse(half_done(state))
    if state == journal.RUNNING:
        if not ask("A move was broken off in the middle. Finish it now?", options):
            return refuse("Nothing was changed.")
    else:
        blockers = look.report(ctx)["blockers"] + steps.obstacles(ctx)
        if blockers:
            return refuse("Nothing was changed, because this stands in the way:", *(f"  - {b}" for b in blockers))
        print(f"Your data moves from {ctx.old} to {ctx.new}. {OLD.name} stops, {NOW.name} takes its place at the same "
              "address, and your agents go on. ./tidier move check shows the details.")
        if not ask("Start now?", options):
            return refuse("Nothing was changed.")
        ctx.journal.begin(**steps.first_look(ctx))
    ctx.log = Log(ctx)
    try:
        journal.forward(ctx, steps.STEPS)
    except Exception as e:
        ctx.log(f"\n{e if isinstance(e, steps.Trouble) else repr(e)}\nSo everything goes back to {OLD.name}.")
        go_back(ctx)
        return 1
    with contextlib.closing(steps.open_database(ctx.database)) as db:
        n = look.counts(db)  # the same numbers as in the report
    ctx.log(f"\nDone. {NOW.name} answers at https://localhost:{ctx.ports['page']} with {n['projects']:,} projects, "
            f"{n['chats']:,} chats and {n['tasks']:,} tasks.")
    for trouble in ctx.troubles:
        ctx.log(f"This didn't work: {trouble}")
    ctx.log(f"If something is wrong, ./tidier move back brings {OLD.name} back. The log is in {ctx.journal.folder}.")
    return 0


def go_back(ctx):
    try:
        journal.backward(ctx, steps.STEPS)
    except Exception as e:
        ctx.log(f"\nThe way back stopped: {e if isinstance(e, steps.Trouble) else repr(e)}\n"
                f"Nothing is lost. ./tidier move back tries again. The log is in {ctx.journal.folder}.")
        raise SystemExit(1) from None
    if ctx.journal.data.get(f"{OLD.slug} ran") and not steps.wait_until(ctx.answers, ctx.patience):
        ctx.log(f"\nEverything is where it was, and {OLD.name} was started, but it doesn't answer yet. "
                f"pm2 logs {OLD.slug}-backend shows why.")
        raise SystemExit(1)
    ctx.log(f"\n{OLD.name} is back, with everything that was done meanwhile.")


def back(ctx, options) -> int:
    ctx.journal.lock()
    state = ctx.journal.load().get("state")
    if not state:
        return refuse("Nothing has moved, so there is no way back to go.")
    if not steps.old_is_there(ctx):
        return refuse(f"There is no way back without {ctx.old}, and that folder is gone. "
                      "If it is still in the trash, put it back where it was first. Nothing was changed.")
    if journal.Journal(ctx.new, "projects.json").load():
        return refuse("The folder with your projects has its new name. Undo that first: ./tidier move projects back")
    if state == journal.MOVED:
        if agents := ctx.trial_agents():
            return refuse(f"Agents that {NOW.name} started are still running, and {OLD.name} doesn't know them: "
                          f"{', '.join(agents)}. Stop them first. Their chats stay.")
        with contextlib.closing(look.open_db(ctx.database)) as db:
            approved = look.approved_at_work(db)
        if approved:
            return refuse(look.NOBODY_ASKS.format("; ".join(approved)))
        if steps.structure(ctx.database) != ctx.journal.data["structure"]:
            return refuse(f"{NOW.name} was updated since and keeps its data in another form that {OLD.name} can't read.")
        if not ask(f"Stop {NOW.name} and start {OLD.name} again, with the same data?", options):
            return refuse("Nothing was changed.")
    ctx.log = Log(ctx)
    go_back(ctx)
    return 0


def remove_old(ctx, options) -> int:
    if ctx.journal.load().get("state") != journal.MOVED:
        return refuse(f"Your data is still in {OLD.name}. First comes ./tidier move run.")
    import remove_old as removal
    return removal.main(ctx, options)


COMMANDS = {"run": run, "back": back, "remove-old": remove_old}


def main(words: list, home: str | None = None, root: str = ROOT) -> int:
    words, folder = list(words), None
    if words[:1] == ["projects"]:
        import projects
        return projects.main(words[1:], home or os.path.expanduser("~"), root)
    if "--from" in words[:-1]:
        at = words.index("--from")
        folder = words[at + 1]
        del words[at:at + 2]
    command, options = (words or [""])[0], words[1:]
    if command not in ("check", *COMMANDS) or set(options) - {"--yes"}:
        print(USAGE)
        return 2
    if os.geteuid() == 0:
        return refuse(f"Start this as the user who installed {OLD.name}, not as root.")
    home = home or os.path.expanduser("~")
    begun = journal.Journal(root).load()
    if begun:
        # The old folder has links now: what was found at the beginning counts.
        found = {"root": begun["old"], "projects": begun["projects"], "ports": begun["ports"]}
    else:
        found = look.describe(folder, home) if folder else look.find_old(home)
    if not found:
        return refuse(f"I don't find {OLD.name} here. If it is in another folder: ./tidier move {command} --from <folder>")
    ctx = steps.Context(home, root, found, dry=command == "check")
    if command == "check":
        return check(ctx)
    if inside_agent(ctx.env):
        return refuse("This was started inside an agent. Open a terminal of your own and start it there.")
    return carry_out(COMMANDS[command], ctx, options, half_done)


def carry_out(command, ctx, options, half_done) -> int:
    # A terminal that closes must not leave a move half done.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        return command(ctx, options)
    except journal.Busy as e:
        return refuse(str(e))
    except KeyboardInterrupt:
        state = ctx.journal.state
        return refuse("", half_done(state) if state in (journal.RUNNING, journal.GOING_BACK) else "Nothing was changed.")


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("This needs Python 3.10 or newer.")
    sys.exit(main(sys.argv[1:]))
