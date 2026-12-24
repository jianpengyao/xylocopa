#!/bin/bash
# Starts and stops Tidier (Linux and macOS), with pm2. ./tidier has the same commands and more.
# Usage:
#   ./run.sh                       — start or restart backend + frontend
#   ./run.sh stop                  — stop both
#   ./run.sh status                — show service status
#   ./run.sh logs                  — follow the logs
#   ./run.sh kill                  — take both out of pm2
#   ./run.sh startup               — enable auto-start on boot
#   ./run.sh build-frontend-if-stale — rebuild dist/ only if src is newer
#   ./run.sh reset-password [...]  — break-glass web UI password reset (--help)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ECOSYSTEM="$SCRIPT_DIR/ecosystem.config.cjs"

# ── Ensure required directories exist ─────────────────────────────────
mkdir -p "$SCRIPT_DIR/data" "$SCRIPT_DIR/logs" "$SCRIPT_DIR/backups" "$SCRIPT_DIR/project-configs"

# pm2 gives the backend a channel to it. In a command that the backend starts
# the channel is closed, and node would end with an error because of it.
unset NODE_CHANNEL_FD NODE_CHANNEL_SERIALIZATION_MODE

# ── Settings: only those in our .env ──────────────────────────────────
# The shell may be one of another installation (a pane of the old app has its PORT,
# DB_PATH and more), and pm2 passes on all that is set here.
unset ${!TIDIER_@} ${!XYLOCOPA_@} ${!XY_@}  # rename_brand: keep
unset PROJECTS_DIR PROJECT_CONFIGS_PATH $(sed -nE 's/^(# )?([A-Z][A-Z0-9_]*)=.*/\2/p' "$SCRIPT_DIR/.env.example" \
    | grep -vE '^(CLAUDE_|OPENAI_API_KEY$)')
if [ -f "$SCRIPT_DIR/.env" ]; then
    set -a; source "$SCRIPT_DIR/.env"; set +a
fi

# ── Break-glass password reset ───────────────────────────────────────
# Dispatched before the pm2 steps so it works with only the venv
# (server running or stopped). See orchestrator/reset_password.py.
if [ "${1:-}" = "reset-password" ]; then
    shift
    PY="$SCRIPT_DIR/.venv/bin/python"
    [ -x "$PY" ] || PY=python3
    cd "$SCRIPT_DIR/orchestrator"
    exec "$PY" reset_password.py "$@"
fi

# ── Frontend stale-detection + auto-rebuild ──────────────────────────
# Since we serve dist/ via `vite preview` (no HMR), restarts must rebuild
# the bundle when src/ has moved ahead of dist/.  Returns 0 if a rebuild
# is needed, 1 if dist/ is up to date.
_needs_frontend_build() {
    local fdir="$SCRIPT_DIR/frontend"
    local dist_index="$fdir/dist/index.html"
    [ -f "$dist_index" ] || return 0   # no dist at all → build
    # Any source file newer than dist/index.html → build.  Excludes
    # dist/, node_modules/, dev-dist/.  Tracks the same file types vite
    # processes plus root-level config (vite.config.js, package.json), and
    # brand.json, which the page takes its name from.
    local newer
    newer=$(find "$fdir" "$SCRIPT_DIR/brand.json" \
        \( -path "$fdir/dist" -o -path "$fdir/node_modules" -o -path "$fdir/dev-dist" \) -prune -o \
        -type f \( -name "*.js" -o -name "*.jsx" -o -name "*.ts" -o -name "*.tsx" \
                -o -name "*.css" -o -name "*.html" -o -name "*.json" \
                -o -name "*.svg" -o -name "*.png" \) \
        -newer "$dist_index" -print 2>/dev/null | head -1)
    [ -n "$newer" ]
}

_build_frontend_if_stale() {
    if _needs_frontend_build; then
        if ! node -e 'const [a, b] = process.versions.node.split(".").map(Number); process.exit(a > 22 || a === 22 && b >= 12 ? 0 : 1)'; then
            echo "Tidier needs Node.js 22.12 or newer. This is $(node --version). Get it from https://nodejs.org." >&2
            return 1
        fi
        echo "Building the app…"
        if ! ( cd "$SCRIPT_DIR/frontend" && npx vite build ); then
            echo "The build failed. Nothing was restarted." >&2
            return 1
        fi
    fi
}

# ── Ensure pm2 is available ──────────────────────────────────────────
if ! command -v pm2 >/dev/null 2>&1; then
    echo "Installing pm2…"
    npm install -g pm2
fi

# ── Names and ports ──────────────────────────────────────────────────
brand() { node -p "require(process.argv[1]).$1" "$SCRIPT_DIR/brand.json"; }
SLUG=$(brand slug)
PORT="${PORT:-$(brand ports.backend)}"
FPORT="${FRONTEND_PORT:-$(brand ports.page)}"

# ── The list that pm2 starts at boot ─────────────────────────────────
# `pm2 save` writes down what is there right now. What other programs have saved
# and don't have there at the moment (the old app after a crash, say) stays in the list.
_save_list() {
    node - "$SLUG" <<'JS'
const fs = require('fs'), path = require('path');
const file = path.join(process.env.PM2_HOME || path.join(require('os').homedir(), '.pm2'), 'dump.pm2');
const read = () => { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return []; } };
const before = read();
require('child_process').execFileSync('pm2', ['save'], { stdio: 'ignore' });
const now = read();
const others = before.filter(p => !p.name.startsWith(`${process.argv[2]}-`) && !now.some(q => q.name === p.name));
if (others.length) fs.writeFileSync(file, JSON.stringify([...now, ...others], null, 2));
JS
}

# ── Our own processes ────────────────────────────────────────────────
# Taken out one at a time, because pm2 stops at the first name that doesn't exist.
_delete_own() {
    for name in backend frontend remote-mcp; do
        pm2 delete "$SLUG-$name" >/dev/null 2>&1 || true
    done
}

# ── Data that are half moved ─────────────────────────────────────────
_no_half_move() {
    if grep -qE '"state": "(running|going back)"' "$SCRIPT_DIR/.move/journal.json" 2>/dev/null; then
        echo "The move of your data was broken off in the middle. ./tidier move check says how to go on." >&2
        exit 1
    fi
}

# ── An update that was broken off ────────────────────────────────────
# It goes back to the version before, and starts that. An update that is at work calls
# this script, too: "./run.sh restart update".
_no_half_update() {
    [ -e "$SCRIPT_DIR/.update/switch.json" ] && [ "$BY" != update ] || return 0
    local python
    # The app has a python that is new enough. The python3 of this computer may not be.
    for python in "$SCRIPT_DIR/.venv/bin/python" "$SCRIPT_DIR/.update/before/.venv/bin/python" python3; do
        "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null && break
    done
    exec "$python" -I "$SCRIPT_DIR/tools/update.py" mend
}

# ── Does pm2 start with this computer? ───────────────────────────────
# Its unit names the pm2 of one Node.js. After a change with nvm that may be gone.
_starts_by_itself() {
    local unit
    unit=$(systemctl show "pm2-$(id -un)" -p UnitFileState -p Environment -p ExecStart 2>/dev/null) || return 1
    grep -qx 'UnitFileState=enabled' <<<"$unit" && grep -qF "PM2_HOME=${PM2_HOME:-$HOME/.pm2}" <<<"$unit" \
        && [ -e "$(sed -n 's/^ExecStart={ path=\([^ ]*\).*/\1/p' <<<"$unit")" ]
}

# ── Command dispatch ──────────────────────────────────────────────────
CMD="${1:-restart}"
BY="${2:-}"

case "$CMD" in
    stop)
        echo "Stopping Tidier..."
        pm2 stop "$ECOSYSTEM" 2>/dev/null || true
        echo "Stopped."
        ;;
    kill)
        _delete_own
        echo "Tidier's processes are gone from pm2. Start it again with ./tidier start."
        ;;
    status)
        pm2 status
        ;;
    logs)
        pm2 logs "/^$SLUG-/" --lines 50
        ;;
    startup)
        _no_half_move
        _no_half_update
        "$SCRIPT_DIR/heal-venv.sh" || echo "heal-venv: continuing despite errors"
        # Only if it isn't running: pm2 would restart it
        curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1 || pm2 start "$ECOSYSTEM" 2>/dev/null || true
        _save_list
        if _starts_by_itself; then
            echo "pm2 already starts with this computer, and Tidier with it."
        else
            pm2 startup || true
            echo "If there is a sudo command above, run it once."
        fi

        # Install tmux user service for cold-boot reliability.
        # tmux servers forked from pm2's systemd cgroup are killed at
        # cold boot; this service starts tmux in user.slice instead.
        if command -v systemctl >/dev/null 2>&1; then
            _TMUX_UNIT_DIR="$HOME/.config/systemd/user"
            _TMUX_UNIT="$_TMUX_UNIT_DIR/$SLUG-tmux.service"
            mkdir -p "$_TMUX_UNIT_DIR"
            cat > "$_TMUX_UNIT" <<'UNIT'
[Unit]
Description=Tidier tmux server
After=default.target

[Service]
Type=oneshot
RemainAfterExit=yes
OOMPolicy=continue
ExecStart=/bin/sh -c 'exec tmux start-server \; set-option -g exit-empty off'

[Install]
WantedBy=default.target
UNIT
            systemctl --user daemon-reload 2>/dev/null || true
            systemctl --user enable "$SLUG-tmux.service" 2>/dev/null || true
            # Enable lingering so user services start at boot without login
            loginctl enable-linger "$(whoami)" 2>/dev/null || true
            echo "tmux starts with this computer, too ($SLUG-tmux.service)."
        fi
        ;;
    build-frontend-if-stale)
        _build_frontend_if_stale
        ;;
    restart|start)
        _no_half_move
        _no_half_update
        echo "Starting Tidier..."
        # Self-heal venv shebangs/activate paths if the project dir was moved
        "$SCRIPT_DIR/heal-venv.sh" || echo "heal-venv: continuing despite errors"
        # Rebuild frontend dist/ if src/ has moved ahead — `vite preview`
        # serves the static bundle, so a stale dist would mask code changes.
        _build_frontend_if_stale || exit 1
        # Delete stale processes first — a prior crash or direct-kill can leave
        # PM2's process table referencing dead PIDs, causing TypeError crashes
        # on `pm2 restart`.  `delete` is idempotent and clears that state.
        _delete_own
        sleep 1   # let PM2 daemon finish cleanup to avoid stale-process race
        # vite and uvicorn may take a moment to let go of their ports
        PORTS=("$FPORT" "$PORT")
        [ -z "${TIDIER_REMOTE_MCP_PUBLIC_HOST:-}" ] || PORTS+=("${TIDIER_REMOTE_MCP_PORT:-$(brand ports.remote)}")
        for i in 1 2 3 4 5; do
            TAKEN=$("$SCRIPT_DIR/tools/ports.sh" "${PORTS[@]}") && break
            sleep 1
        done
        if [ -n "$TAKEN" ]; then
            printf '%s\n' "$TAKEN" "Tidier did not start. Stop that program, or give Tidier another port in .env:" \
                "PORT ($PORT) is only used inside this computer, FRONTEND_PORT ($FPORT) is part of the address on your phone." >&2
            exit 1
        fi
        pm2 start "$ECOSYSTEM"

        _wait() {  # what, address, seconds
            echo -n "Waiting for $1..."
            for i in $(seq 1 "$3"); do
                if curl -sfk "$2" >/dev/null 2>&1; then
                    echo " ready!"
                    return 0
                fi
                echo -n "."
                sleep 1
            done
            echo " no answer yet."
            return 1
        }
        RUNNING=1
        _wait "the server" "http://localhost:${PORT}/api/health" 30 || RUNNING=0
        _wait "the page" "https://localhost:${FPORT}" 15 || RUNNING=0

        echo ""
        pm2 status
        echo ""
        # Refresh dump.pm2 so a future reboot resurrects the current config.
        # pm2 resurrect replays dump.pm2 verbatim — it does not re-read
        # ecosystem.config.cjs or .env — so a stale dump would bring the
        # service back with whatever env was saved last, not what's running now.
        _save_list || true
        if [ "$(uname -s)" = Darwin ]; then
            ADDRESS=$(ipconfig getifaddr en0 || ipconfig getifaddr en1 || true)
        else
            ADDRESS=$(hostname -I 2>/dev/null | awk '{print $1}')
        fi
        if [ $RUNNING = 1 ]; then
            echo "Tidier is running. Open https://${ADDRESS:-localhost}:${FPORT} on your phone."
        else
            echo "Tidier doesn't answer yet. ./tidier check says why."
        fi
        ;;
    *)
        echo "Usage: ./run.sh [start|stop|restart|status|logs|kill|startup|build-frontend-if-stale|reset-password]"
        exit 1
        ;;
esac
