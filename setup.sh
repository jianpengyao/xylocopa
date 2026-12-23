#!/usr/bin/env bash
set -euo pipefail

# Installs Tidier (Linux and macOS).
#
# In a clone:      ./setup.sh
# In one line:     curl -fsSL https://raw.githubusercontent.com/jianpengyao/xylocopa/main/setup.sh | bash

REPO="https://github.com/jianpengyao/xylocopa.git"
BRANCH="main"  # as in brand.json: the default branch may still hold the old app
INSTALL_DIR="${TIDIER_DIR:-$HOME/tidier}"

is_tidier() { grep -q '^  "name": "Tidier"' "$1/brand.json" 2>/dev/null && [ -f "$1/install.js" ]; }

# ── Node.js ──────────────────────────────────────────────────────────
new_enough() {  # 22.12 or newer
    local major=${1%%.*} rest=${1#*.}
    [ "$major" -gt 22 ] || { [ "$major" -eq 22 ] && [ "${rest%%.*}" -ge 12 ]; }
}
if ! command -v node >/dev/null 2>&1; then
    if [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
        echo "[+] Installing Node.js..."
        brew install node
    elif command -v apt-get >/dev/null 2>&1; then
        version=$(apt-cache show nodejs 2>/dev/null | sed -n 's/^Version: \([0-9]*:\)*\([0-9]*\.[0-9]*\).*/\2/p' | head -1)
        if [ -n "$version" ] && new_enough "$version"; then
            echo "[+] Installing Node.js $version..."
            sudo apt-get update -qq && sudo apt-get install -y -qq nodejs npm
        fi
    fi
fi
have=$(node -p process.versions.node 2>/dev/null || true)
if [ -z "$have" ] || ! new_enough "$have"; then
    echo "[x] Tidier needs Node.js 22.12 or newer. This computer has ${have:-none}."
    echo "    Get it from https://nodejs.org, then run this again."
    exit 1
fi

# ── The code: this clone, or a new one ───────────────────────────────
here=$(cd "$(dirname "${BASH_SOURCE[0]:-}")" && pwd)
if [ -n "${BASH_SOURCE[0]:-}" ] && is_tidier "$here"; then
    cd "$here"
elif is_tidier "$INSTALL_DIR"; then
    echo "[+] Tidier is already in $INSTALL_DIR"
    cd "$INSTALL_DIR"
else
    if [ -e "$INSTALL_DIR" ] && [ -n "$(ls -A "$INSTALL_DIR")" ]; then
        echo "[x] $INSTALL_DIR holds something else. Pick another folder: TIDIER_DIR=/path/to/folder"
        exit 1
    fi
    command -v git >/dev/null 2>&1 || { echo "[x] Install git first, then run this again."; exit 1; }
    echo "[+] Getting Tidier into $INSTALL_DIR..."
    git clone --branch "$BRANCH" "$REPO" "$INSTALL_DIR"
    if ! is_tidier "$INSTALL_DIR"; then
        echo "[x] The branch $BRANCH of $REPO is not Tidier. Nothing was installed. You can delete $INSTALL_DIR."
        exit 1
    fi
    cd "$INSTALL_DIR"
fi

# With curl | bash the rest of this script is the input, so the questions go to the terminal.
if [ ! -t 0 ] && { : </dev/tty; } 2>/dev/null; then
    exec node install.js </dev/tty
fi
exec node install.js
