"""When Xylocopa puts its header into CLAUDE.md and PROGRESS.md, what the user wrote stays whole."""

import pytest

from project_scaffolder import scaffold_project
from tests.test_project_lifecycle import home  # noqa: F401

NOTES = "# Räume\n\n- Türen öffnen nach außen\n"


@pytest.mark.parametrize("name", ["CLAUDE.md", "PROGRESS.md"])
@pytest.mark.parametrize("start, encoding", [
    (b"", "utf-8"), (b"\xef\xbb\xbf", "utf-8"), (b"", "latin-1"), (b"\xff\xfe", "utf-16-le"),  # the last: PowerShell
])
def test_text_in_another_encoding(home, name, start, encoding):
    folder = home / "projects" / "app"
    folder.mkdir()
    (folder / name).write_bytes(start + NOTES.encode(encoding))
    scaffold_project("app", str(folder))
    kept = (folder / name).read_bytes()
    line = "- Türen öffnen nach außen"
    assert line.encode() in kept or line.encode(encoding) in kept


@pytest.mark.parametrize("name", ["CLAUDE.md", "PROGRESS.md"])
def test_a_file_that_can_not_be_read_is_not_replaced(home, name, monkeypatch):
    """For example on a disk with a bad sector, or a network drive that is gone for a moment."""
    folder = home / "projects" / "app"
    folder.mkdir()
    (folder / name).write_text(NOTES)
    real_open = open

    def bad_disk(file, mode="r", *args, **kwargs):
        if str(file) == str(folder / name) and "r" in mode:
            raise OSError(5, "Input/output error")
        return real_open(file, mode, *args, **kwargs)

    with monkeypatch.context() as bad:
        bad.setattr("builtins.open", bad_disk)
        scaffold_project("app", str(folder))
    assert NOTES in (folder / name).read_text()
