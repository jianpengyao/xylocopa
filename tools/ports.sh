#!/usr/bin/env bash
# Usage: tools/ports.sh 8439 8440 ...
# One line for each port that a program listens on; exit code 1 if there is one.
taken=0
for port; do
    if command -v ss >/dev/null 2>&1; then
        line=$(ss -ltnpH "sport = :$port" 2>/dev/null)
        [ -n "$line" ] || continue
        pid=$(sed -n 's/.*pid=\([0-9]*\).*/\1/p' <<<"$line" | head -1)
    else
        pid=$(lsof -tnP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null | head -1)
        [ -n "$pid" ] || continue
    fi
    taken=1
    if [ -n "$pid" ]; then
        echo "Port $port is in use by: $(ps -o args= -p "$pid" | cut -c1-100) (process $pid)."
    else
        echo "Port $port is in use by a program of another user."
    fi
done
exit $taken
