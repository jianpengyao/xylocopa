"""What projects are called.

`Project.name` is the address of a project: its folder, its key in the database and
a part of its links. `Project.display_name` is what the user sees. It can change at
any time, while agents work, and nothing has to move.

The folder can be renamed, too. Old chats still name files by its former name then:
in the address of a picture (/api/files/<name>/plots/loss.png) and in its whole path.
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


def path_in_project(path: str, project: str, folder: str, names: dict[str, str]) -> str | None:
    """"plots/loss.png" for a path that begins with a former name of the project
    or with the folder of that name. Addresses have no slash at the start."""
    path = path.lstrip("/")
    for was, now in names.items():
        if now == project:
            for start in (os.path.join(os.path.dirname(folder), was).lstrip("/"), was):
                if path.startswith(start + "/"):
                    return path[len(start) + 1:]
    return None
