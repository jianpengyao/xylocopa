"""Names that projects had before they were renamed.

Old chats still name files by them: in the address of a picture
(/api/files/<name>/plots/loss.png) and in its whole path. This is only for finding
such files: whoever changes a project has to use the name that it has now.
"""

import json
import os

from auth import get_config, set_config

KEY = "former_project_names"


def read(db) -> dict[str, str]:
    """{former name: name now}"""
    return json.loads(get_config(db, KEY) or "{}")


def remember(db, old: str, new: str) -> None:
    """The caller commits, together with the new name itself."""
    names = {former: new if now == old else now for former, now in read(db).items()}
    names[old] = new
    names.pop(new, None)  # the project has got this one back
    set_config(db, KEY, json.dumps(names), commit=False)


def path_in_project(path: str, project: str, folder: str, names: dict[str, str]) -> str | None:
    """"plots/loss.png" for a path that begins with a former name of the project
    or with the folder of that name. Addresses have no slash at the start."""
    path = path.lstrip("/")
    for former, now in names.items():
        if now == project:
            for start in (os.path.join(os.path.dirname(folder), former).lstrip("/"), former):
                if path.startswith(start + "/"):
                    return path[len(start) + 1:]
    return None
