"""project-configs/registry.yaml: the projects that every start loads into the database.

The backend and the MCP server of every agent use this file, so a change
replaces it whole.
"""

import os

import yaml

from settings_file import replace_file


def read_registry(path: str) -> dict:
    """What the file says, with a list under "projects": an empty one if there is
    no file, or nothing in it."""
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    data["projects"] = data.get("projects") or []
    return data


def write_registry(path: str, data: dict):
    replace_file(os.path.realpath(path), yaml.dump(data, default_flow_style=False))
