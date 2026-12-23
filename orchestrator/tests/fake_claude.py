"""A program named "claude" in real tmux panes, for code that looks for Claude's
process. It writes what is typed into it to a file, and ends at "exit"."""

import os
import subprocess
import time

SCRIPT = """#!/bin/sh
[ "$1" = stubborn ] && trap '' TERM
echo started >> "{log}"
while read -r line; do
  [ "$line" = exit ] && exit
  printf '%s\\n' "$line" >> "{log}"
done
"""


class FakeClaude:
    def __init__(self, folder):
        self.folder = folder
        self.processes = []  # those of in_a_terminal
        os.makedirs(folder / "bin")

    def _new_program(self, name):
        """The command to start it, and the file that shows what was typed."""
        log = str(self.folder / f"typed-{name}")
        program = self.folder / "bin" / name / "claude"
        program.parent.mkdir()
        program.write_text(SCRIPT.format(log=log))
        program.chmod(0o755)
        return str(program), log

    def pane(self, session, cwd, *args, beside=None):
        """Start it in a new tmux session, under a shell as in a terminal, or in a
        second pane of the session `beside`. Returns the pane."""
        program, log = self._new_program(session)
        where = ["split-window", "-d", "-t", beside] if beside else ["new-session", "-d", "-s", session]
        made = subprocess.run(
            ["tmux", *where, "-P", "-F", "#{pane_id}", "-c", str(cwd),
             f"{program} {' '.join(args)}; exec sleep 100"], check=True, capture_output=True, text=True)
        self._wait(log)
        return made.stdout.strip()

    def in_a_terminal(self, cwd, *args):
        """Start it outside of tmux. Returns the process."""
        program, log = self._new_program(f"terminal{len(os.listdir(self.folder / 'bin'))}")
        process = subprocess.Popen([program, *args], cwd=str(cwd), stdin=subprocess.PIPE)
        self.processes.append(process)
        self._wait(log)
        return process

    def typed(self, session):
        """The lines that were typed into the session."""
        with open(self.folder / f"typed-{session}") as f:
            return f.read().splitlines()[1:]

    @staticmethod
    def _wait(log):
        for _ in range(1000):
            if os.path.exists(log):
                return
            time.sleep(0.01)
        raise AssertionError("It did not start")
