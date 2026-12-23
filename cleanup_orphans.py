#!/usr/bin/env python3
"""Clean up session JSONL files and output logs of agents that are no longer in
the database. The rules are in orchestrator/orphan_cleanup.py.

Run from the project directory:
    .venv/bin/python cleanup_orphans.py           # dry run (shows what would be deleted)
    .venv/bin/python cleanup_orphans.py --delete  # actually delete
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "orchestrator"))

from config import DB_PATH


def main():
    if not os.path.isfile(DB_PATH):  # opening it would create an empty one
        sys.exit(f"Database not found: {os.path.abspath(DB_PATH)}")
    from orphan_cleanup import delete_orphans, scan_orphans

    found = scan_orphans()
    found["orphan_projects"] = []  # this script deletes files only, no rows
    for f in found["orphan_sessions"] + found["orphan_logs"]:
        print(f"  {f['path']}  ({f['size'] / 1024:.1f} KB)")
    for d in found["empty_dirs"]:
        print(f"  Empty dir: {d}")
    print(
        f"{found['orphan_session_count']} session files, {found['orphan_log_count']} log files "
        f"({found['total_bytes'] / 1024 / 1024:.1f} MB), {found['empty_dir_count']} empty dirs"
    )
    if "--delete" not in sys.argv:
        print("\nThis was a dry run. Re-run with --delete to actually remove files.")
        return
    done = delete_orphans(found)
    print(
        f"\nDeleted {done['deleted_sessions']} session files, {done['deleted_logs']} log files, "
        f"{done['deleted_dirs']} empty dirs."
    )


if __name__ == "__main__":
    main()
