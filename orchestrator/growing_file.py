"""Going on with a file where the last look at it stopped.

Transcripts only grow, and those of long sessions have hundreds of MB. Reading
one from its start for every new line kept a processor core busy.
"""

import os

# So much of what was read last is compared before going on after it.
_TAIL = 4096


class GrowingFile:
    """The lines of a file, each given out until it is marked as done."""

    def __init__(self):
        self._start_over(None)

    def _start_over(self, file_id):
        self._file_id = file_id
        self._offset = 0
        self._tail = b""

    def new_lines(self, path: str) -> tuple[list[bytes], bool]:
        """The complete lines that are not done, and whether they begin at the
        start again: the first time, and when the file is another one or was
        rewritten. Raises OSError if it can't be read."""
        with open(path, "rb") as f:
            stat = os.fstat(f.fileno())
            f.seek(max(0, self._offset - len(self._tail)))
            if (path, stat.st_dev, stat.st_ino) != self._file_id or f.read(len(self._tail)) != self._tail:
                self._start_over((path, stat.st_dev, stat.st_ino))
                f.seek(0)
            lines = f.readlines()
        if lines and not lines[-1].endswith(b"\n"):
            lines.pop()  # still being written
        return lines, self._offset == 0

    def done(self, lines: list[bytes]):
        """These, the next ones of new_lines, needn't be given out again."""
        if lines:
            self._offset += sum(map(len, lines))
            self._tail = lines[-1][-_TAIL:]
