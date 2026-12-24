#!/usr/bin/env bash
# Gets the newest version of Tidier and restarts it.
# Usage:  ./upgrade.sh, or ./tidier update

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

B='\033[1m'; GREEN='\033[32m'; YELLOW='\033[33m'; R='\033[0m'
info()  { echo -e "  ${GREEN}+${R} $1"; }
warn()  { echo -e "  ${YELLOW}!${R} $1"; }

echo -e "\n  ${B}Update Tidier${R}\n"

# ── Follow the repository to its new address ────────────────────────
# GitHub redirects the old ones only until somebody else takes those names.
old_origin=$(git config --get remote.origin.url || true)
new_origin=$(printf '%s' "$old_origin" | sed -E 's#([Gg]it[Hh]ub\.com[:/])(jyao97|jianpengyao)/([Aa]gent[Hh]ive|[Xx]ylocopa)(\.git)?/?$#\1jianpengyao/tidier\4#')
if [ "$new_origin" != "$old_origin" ] && git remote set-url origin "$new_origin"; then
    info "The repository has moved: origin is now jianpengyao/tidier on GitHub"
fi

# ── Pull latest code ────────────────────────────────────────────────
info "Getting the newest version…"
# npm may have rewritten it, and then git would refuse. Nobody changes it by hand.
git checkout -q -- frontend/package-lock.json
git pull --ff-only || { warn "Couldn't update. The lines above say why."; exit 1; }

# ── Update Python dependencies ──────────────────────────────────────
if [ -f "$SCRIPT_DIR/.venv/bin/pip" ]; then
    info "Python packages…"
    "$SCRIPT_DIR/.venv/bin/pip" install -q -r "$SCRIPT_DIR/orchestrator/requirements.txt"
else
    warn "Run ./setup.sh first."; exit 1
fi

# ── Update frontend dependencies ────────────────────────────────────
if [ -f "$SCRIPT_DIR/frontend/package.json" ]; then
    info "Packages of the app…"
    (cd "$SCRIPT_DIR/frontend" && npm install --no-save --silent)
fi

# ── Restart services ────────────────────────────────────────────────
if command -v pm2 >/dev/null 2>&1; then
    "$SCRIPT_DIR/run.sh" restart
else
    warn "Start it with ./run.sh."
fi

echo -e "\n  ${GREEN}${B}Done.${R}\n"
