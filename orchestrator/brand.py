"""The names of the app, from brand.json: the present one and the former ones.

Old chats, logins and files still have the former names. Code that has to
understand them takes them from here (ALL, PREVIOUS) and spells none of them out.
Settings such as TIDIER_ALLOWED_HOSTS stand in the code as they do in .env.

Only the standard library here: the git hook pre-push runs on any python3.
"""

import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Brand:
    def __init__(self, data: dict):
        self.name = data["name"]
        self.slug = slug = data["slug"]
        self.env = data["env"]  # how its environment variables begin
        self.ports = data.get("ports", {})  # defaults: page, backend, remote
        self.repo, self.branch = data.get("repo", ""), data.get("branch", "")  # on GitHub
        self.folder = f".{slug}"  # in the home folder, and in a project
        self.uploads = f".{slug}/uploads"
        self.projects_folder = f"{slug}-projects"
        self.internal_project = data.get("internal_project", f".{slug}-internal")
        self.git_email = f"{slug}@localhost"
        short = data["short"]
        self.prefix = f"{short}-"  # of agents' tmux sessions, and of files in /tmp
        self.session_token = f"{short}s_"
        self.ws_ticket = f"{short}t_"
        self.duet_token = f"{short}r_"

    def var(self, name: str) -> str:
        """An environment variable that agents get: AGENT_ID or HOOK_NONCE."""
        return f"{self.env[-1]}_{name}"


def _read(path: str) -> dict:
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return json.load(f)


_data = _read("brand.json")
NOW = Brand(_data)
PREVIOUS = [Brand(data) for data in _data["previous"]]
ALL = [NOW, *PREVIOUS]
PORTS = NOW.ports

# There once the data of an installation with the last name was moved here:
# {"root": its folder}. Its tmux sessions and its MCP server are ours from then
# on. Until then it may still be running, and nothing of it is touched.
_MOVED = "data/moved-from.json"
OWN, OWN_ROOTS = [NOW], [ROOT]
if os.path.exists(os.path.join(ROOT, _MOVED)):
    OWN.append(PREVIOUS[0])
    OWN_ROOTS.append(_read(_MOVED)["root"])
