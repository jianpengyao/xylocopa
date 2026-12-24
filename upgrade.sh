#!/usr/bin/env bash
# Gets the newest version of Tidier and restarts it. tools/update.py does the work.
# Usage:  ./upgrade.sh, or ./tidier update

ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY=python3
exec "$PY" -I "$ROOT/tools/update.py" "$@"
