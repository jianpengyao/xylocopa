"""Going on with a file where the last look at it stopped.

Transcripts only grow, and those of long sessions have hundreds of MB. Reading
one from its start for every new line kept a processor core busy.
"""

import os
from collections.abc import Callable, Iterator

# So much before the place where it stopped is compared before going on there.
_TAIL = 4096


class GrowingFile:
    """The lines of a file, each given out until it is marked as done."""

    def __init__(self):
        self._path = ""
        self._start_over(None)

    def _start_over(self, file_id):
        self._file_id = file_id
        self._offset = 0  # all lines before it are done
        self._tail = b""

    def new_lines(self, path: str, start_over: Callable[[], None]) -> Iterator[bytes]:
        """The complete lines that are not done. *start_over* is called first if
        they begin at the start: the first time, and when the file is another
        one or was rewritten. Raises OSError if it can't be read."""
        with open(path, "rb") as f:
            stat = os.fstat(f.fileno())
            file_id = (path, stat.st_dev, stat.st_ino)
            f.seek(self._offset - len(self._tail))
            if file_id != self._file_id or f.read(len(self._tail)) != self._tail:
                self._start_over(file_id)
                f.seek(0)
            if self._offset == 0:
                start_over()
            self._path = path
            self._ends = [self._offset]
            for line in f:
                if not line.endswith(b"\n"):
                    break  # still being written
                self._ends.append(self._ends[-1] + len(line))
                yield line

    def done(self, number: int):
        """So many of the lines that new_lines gave needn't be given out again."""
        if number:
            offset = self._ends[number]
            with open(self._path, "rb") as f:
                f.seek(max(0, offset - _TAIL))
                self._tail = f.read(min(offset, _TAIL))
            self._offset = offset
