"""Runs tests/test_old_names.py as if the app had its next name already. Goes with the rename."""

import json
import os
import shutil
import subprocess
import sys

import pytest

import brand

NEXT = {"name": "Tidier", "slug": "tidier", "env": ["TIDIER"], "short": "td",
        "ports": {"page": 8439, "backend": 8440, "remote": 8441}}


@pytest.mark.skipif(brand.NOW.slug == NEXT["slug"], reason="it has that name now")
def test_what_has_the_old_names(tmp_path):
    with open(os.path.join(brand.ROOT, "brand.json"), encoding="utf-8") as f:
        now = json.load(f)
    (tmp_path / "brand.json").write_text(json.dumps({**NEXT, "previous": [now, *now["previous"]]}))
    os.symlink(os.path.join(brand.ROOT, "orchestrator"), tmp_path / "orchestrator")
    shutil.copytree(os.path.join(brand.ROOT, "tools", "git-hooks"), tmp_path / "tools" / "git-hooks")
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
                           tmp_path / "orchestrator" / "tests" / "test_old_names.py"], cwd=tmp_path,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and " passed" in done.stdout and "skipped" not in done.stdout, done.stdout
