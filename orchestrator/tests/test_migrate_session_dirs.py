"""A moved project keeps its chats, and never takes those of another project."""

import json

import pytest

import session_cache


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(session_cache, "CLAUDE_HOME", str(tmp_path / "claude"))
    monkeypatch.setattr(session_cache, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(session_cache, "_encoded_name_cache", {})
    (tmp_path / "claude" / "projects").mkdir(parents=True)
    (tmp_path / "projects").mkdir()
    return tmp_path


def chats_of(home, path, *cwds):
    """The Claude session folder of the project at `path`; its transcript names `cwds`."""
    folder = home / "claude" / "projects" / session_cache.encode_project_path(str(path))
    folder.mkdir()
    lines = [{"type": "summary"}] + [{"type": "user", "cwd": str(c)} for c in cwds or (path,)]
    (folder / "s1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    return folder


def project(home, name):
    path = home / "projects" / name
    path.mkdir()
    return path


def test_moved_project_takes_its_chats_and_their_cache(home):
    old = chats_of(home, home / "work" / "mast3r")
    cache = home / "cache" / old.name
    cache.mkdir(parents=True)
    new = project(home, "mast3r")

    assert session_cache.migrate_session_dirs(str(new)) is True
    assert not old.exists()
    target = session_cache.encode_project_path(str(new))
    assert (home / "claude" / "projects" / target / "s1.jsonl").exists()
    assert (home / "cache" / target).is_dir() and not cache.exists()


def test_name_that_only_ends_the_same_is_another_project(home):
    """'/x/client-paper' and '/x/client/paper' give the same folder name."""
    other = chats_of(home, home / "projects" / "client-paper")
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is False
    assert other.is_dir()


def test_project_that_is_still_there_keeps_its_chats(home):
    (home / "work" / "paper").mkdir(parents=True)
    other = chats_of(home, home / "work" / "paper")
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is False
    assert other.is_dir()


def test_old_path_that_leads_to_the_project_counts_as_moved(home):
    new = project(home, "paper")
    (home / "old-name").symlink_to(home / "projects")
    chats_of(home, home / "old-name" / "paper")
    assert session_cache.migrate_session_dirs(str(new)) is True


def test_two_old_folders_none_is_taken(home):
    folders = [chats_of(home, home / place / "paper") for place in ("a", "b")]
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is False
    assert all(f.is_dir() for f in folders)


@pytest.mark.parametrize("cwds", [["former"], ["former", "work"]])
def test_a_folder_and_the_link_with_its_former_name_are_one(home, cwds):
    """./tidier move projects gives the folder of the projects a new name and leaves links."""
    folder = chats_of(home, home / "work" / "paper", home / cwds[0] / "paper")
    former = session_cache.encode_project_path(str(home / "former" / "paper"))
    folder.with_name(former).symlink_to(folder)
    if "work" in cwds:  # a chat since then
        (folder / "s2.jsonl").write_text(json.dumps({"cwd": str(home / "work" / "paper")}) + "\n")
    new = project(home, "paper")
    assert session_cache.migrate_session_dirs(str(new)) is True
    taken = folder.with_name(session_cache.encode_project_path(str(new)))
    assert (taken / "s1.jsonl").exists() and not taken.is_symlink() and not folder.exists()


def test_a_folder_kept_elsewhere_stays_there(home):
    folder = chats_of(home, home / "work" / "paper")
    folder.rename(home / "chats of paper")
    folder.symlink_to(home / "chats of paper")
    new = project(home, "paper")
    assert session_cache.migrate_session_dirs(str(new)) is True
    taken = folder.with_name(session_cache.encode_project_path(str(new)))
    assert taken.is_symlink() and (taken / "s1.jsonl").exists() and not folder.is_symlink()


def test_path_after_a_cd_does_not_decide(home):
    chats_of(home, home / "work" / "paper", home / "work" / "paper" / "src", home / "work" / "paper")
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is True


def test_folder_without_a_readable_path_stays(home):
    folder = chats_of(home, home / "work" / "paper")
    (folder / "s1.jsonl").write_text('{"type": "summary"}\nnot json "cwd": 5\n')
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is False


def test_existing_target_is_not_touched(home):
    new = project(home, "paper")
    chats_of(home, new)
    old = chats_of(home, home / "work" / "paper")
    assert session_cache.migrate_session_dirs(str(new)) is False
    assert old.is_dir()


def test_a_transcript_that_cannot_be_read_is_no_obstacle(home):
    """A container that runs as root leaves such files in a shared ~/.claude."""
    folder = chats_of(home, home / "work" / "paper")
    (folder / "s1.jsonl").chmod(0)
    assert session_cache.migrate_session_dirs(str(project(home, "paper"))) is False
    chats_of(home, home / "moved" / "paper")
    assert session_cache.migrate_session_dirs(str(home / "projects" / "paper")) is True
