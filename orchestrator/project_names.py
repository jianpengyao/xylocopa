"""What projects are called.

`Project.name` is the address of a project: its folder, its key in the database and
a part of its links. `Project.display_name` is what the user sees. It can change at
any time, while agents work, and nothing has to move.

The folder can be renamed, too. Old chats still name files by its former name then:
in the address of a picture (/api/files/<name>/plots/loss.png) and in its whole path.
`Folders` knows where such a path leads.
"""

import json
import os

from fastapi import HTTPException

from auth import get_config, set_config
from models import Project

FORMER_KEY = "former_project_names"


def checked(db, typed, project: str = "") -> str:
    """What the user typed as the name on screen. Refused if another project than
    this one is called that: nobody could tell them apart."""
    shown = " ".join(typed.split()) if isinstance(typed, str) else ""
    if not shown or len(shown) > 100:
        raise HTTPException(status_code=400, detail="A name has 1 to 100 characters")
    other = db.query(Project).filter(Project.display_name == shown, Project.name != project).first()
    if other:
        which = "An archived" if other.archived else "Another"
        raise HTTPException(status_code=409, detail=f"{which} project is called '{shown}' already")
    return shown


def folder_taken(project: Project) -> HTTPException:
    said = (f"Project '{project.name}' already exists" if project.display_name == project.name
            else f"The folder '{project.name}' belongs to the project '{project.display_name}'")
    return HTTPException(status_code=409, detail=said)


# ---- Former names of a folder, only for finding files ----

def former(db) -> dict[str, str]:
    """{former name: name now}"""
    return json.loads(get_config(db, FORMER_KEY) or "{}")


def remember(db, old: str, new: str) -> None:
    """The caller commits, together with the new name itself."""
    names = {was: new if now == old else now for was, now in former(db).items()}
    names[old] = new
    names.pop(new, None)  # the project has got this one back
    set_config(db, FORMER_KEY, json.dumps(names), commit=False)


def now(db, name: str) -> str:
    """What a project is called now that somebody noted by this name."""
    return name if db.get(Project, name) else former(db).get(name, name)


class Folders:
    """Which project a path leads into. Made for one request: what was looked up is kept.

    The folder of a project goes by several names: that of `Project.path`, that of the
    place where it really is if this is a link, and those it had before.
    """

    def __init__(self, paths: dict[str, str], names: dict[str, str]):
        self.paths = {project: path.rstrip("/") for project, path in paths.items()}
        self.names = names  # former()
        self._real: dict[str, str] = {}
        self._now: dict[str, list[str]] = {}

    @classmethod
    def of(cls, db) -> "Folders":
        return cls(dict(db.query(Project.name, Project.path).all()), former(db))

    def real(self, project: str) -> str:
        if project not in self._real:
            self._real[project] = os.path.realpath(self.paths[project])
        return self._real[project]

    def now(self, project: str) -> list[str]:
        """The folder as a whole path. Its agents work in the place where a link leads, and write that."""
        if project not in self._now:
            self._now[project] = list(dict.fromkeys((self.paths[project], self.real(project))))
        return self._now[project]

    def before(self, project: str) -> list[str]:
        parent = os.path.dirname(self.paths[project])
        return [os.path.join(parent, was) for was, now in self.names.items() if now == project]

    def called(self, project: str) -> list[str]:
        """What the folder is or was called."""
        places = [*self.now(project), *self.before(project)]
        return list(dict.fromkeys((project, *map(os.path.basename, places))))

    def inside(self, path: str, project: str) -> str | None:
        """"plots/loss.png" for a whole path into this project. Its first slash may be
        missing, as in the address of a file."""
        places = [*self.now(project), *self.before(project)]
        return _after(path, places) or _after(_without_links(path), places)

    def after_name(self, path: str, project: str) -> str | None:
        """The same for "shop/plots/loss.png", if that is what the folder is or was called."""
        return _after(path, self.called(project))

    def owner(self, path: str, but: str) -> tuple[str, str] | None:
        """(project, "plots/loss.png") for a whole path into another project than this one.
        A name that was given to a new project belongs to that."""
        others = [project for project in self.paths if project != but]
        for way in dict.fromkeys((path, _without_links(path))):
            for places in (self.now, self.before):
                for project in others:
                    if rest := _after(way, places(project)):
                        return project, rest
        return None

    def moved(self, path: str, project: str) -> list[str]:
        """["plots/loss.png"] for a path into a folder called like this project that isn't
        there: it was moved by hand, or the path is from another computer. If it is there,
        it is another folder of the same name. An agent's own copy of the project in a
        temporary folder is another one, too, also when it is gone."""
        parts = path.strip("/").split("/")
        if parts[0] in ("tmp", "var", "private"):
            return []
        names = self.called(project)
        return ["/".join(parts[i + 1:]) for i, part in enumerate(parts[:-1])
                if part in names and not os.path.isdir("/" + "/".join(parts[:i + 1]))]


def _without_links(path: str) -> str:
    """The folder of all projects can be a link, too, and nothing has to be there any more."""
    return os.path.realpath("/" + path.lstrip("/"))


def _after(path: str, starts: list[str]) -> str | None:
    path = path.lstrip("/")
    for start in starts:
        start = start.lstrip("/") + "/"
        if path.startswith(start):
            return path[len(start):].lstrip("/") or None
    return None
