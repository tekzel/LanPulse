#!/usr/bin/env bash
set -euo pipefail

# LanPulse single-command bootstrapper for Linux (KDE Neon, Linux Mint, Ubuntu, etc.).
# Interactive usage:
#   curl -sL tekzel.github.io/lp | bash
# Non-interactive usage:
#   curl -sL tekzel.github.io/lp | bash -s -- --server --autostart --enable-wol --password "<PW>"
#   curl -sL tekzel.github.io/lp | bash -s -- --client --autostart --enable-wol --password "<PW>"

REPO_URL="${LANPULSE_REPO:-https://github.com/tekzel/LanPulse}"
BRANCH="${LANPULSE_BRANCH:-main}"
INSTALL_DIR="${LANPULSE_DIR:-$HOME/.local/share/lanpulse-src}"

echo "============================================"
echo "  LanPulse Bootstrapper"
echo "============================================"

need_apt=()
command -v python3 >/dev/null 2>&1 || need_apt+=(python3)
command -v curl >/dev/null 2>&1 || need_apt+=(curl)
command -v git >/dev/null 2>&1 || need_apt+=(git)

if ! python3 -c "import dbus" >/dev/null 2>&1; then
    need_apt+=(python3-dbus)
fi
if ! python3 -c "from gi.repository import GLib" >/dev/null 2>&1; then
    need_apt+=(python3-gi)
fi
if ! python3 -c "from PySide6 import QtWidgets" >/dev/null 2>&1 && ! python3 -c "from PyQt5 import QtWidgets" >/dev/null 2>&1; then
    need_apt+=(python3-pyqt5)
fi

if [[ ${#need_apt[@]} -gt 0 ]]; then
    if command -v apt-get >/dev/null 2>&1; then
        echo "Installing bootstrap dependencies: ${need_apt[*]}"
        sudo apt-get update
        sudo apt-get install -y "${need_apt[@]}"
    else
        echo "Warning: Please install missing packages manually: ${need_apt[*]}" >&2
    fi
fi

mkdir -p "$(dirname "$INSTALL_DIR")"

if [[ -d "$INSTALL_DIR/.git" ]]; then
    echo "Updating LanPulse in $INSTALL_DIR ..."
    git -C "$INSTALL_DIR" fetch origin "$BRANCH" --depth 1 >/dev/null 2>&1 || true
    git -C "$INSTALL_DIR" reset --hard "origin/$BRANCH" >/dev/null 2>&1 || git -C "$INSTALL_DIR" pull --ff-only || true
else
    rm -rf "$INSTALL_DIR"
    echo "Downloading LanPulse from $REPO_URL ..."
    git clone --depth 1 --branch "$BRANCH" "$REPO_URL.git" "$INSTALL_DIR"
fi

if [[ $# -gt 0 ]]; then
    echo "Running installer with arguments: $*"
    exec bash "$INSTALL_DIR/install.sh" "$@"
fi

# Interactive wizard when run without arguments (read from /dev/tty so curl|bash works)
TTY_IN="/dev/tty"
if [[ ! -r "$TTY_IN" ]]; then
    echo "No interactive TTY available. Pass flags explicitly, e.g.:" >&2
    echo "  curl -sL tekzel.github.io/lp | bash -s -- --client --autostart --enable-wol --password \"<PW>\"" >&2
    exit 1
fi

echo ""
echo "Select installation role for this computer:"
echo "  1) Client (recommended for secondary PCs — minimal tray companion + agent)"
echo "  2) Server (recommended for main PC — full dashboard + tray + Plasma 6 desktop widget + agent)"
read -r -p "Choice [1/2, default 1]: " ROLE_CHOICE < "$TTY_IN"
ROLE_FLAG="--client"
if [[ "$ROLE_CHOICE" == "2" ]]; then
    ROLE_FLAG="--server"
fi

read -r -p "Enable Wake-on-LAN on wired Ethernet? [Y/n]: " WOL_CHOICE < "$TTY_IN"
INSTALL_ARGS=("$ROLE_FLAG")
if [[ -z "$WOL_CHOICE" || "$WOL_CHOICE" =~ ^[Yy]$ ]]; then
    INSTALL_ARGS+=(--enable-wol)
fi

read -r -p "Start LanPulse automatically on login? [Y/n]: " AS_CHOICE < "$TTY_IN"
if [[ -z "$AS_CHOICE" || "$AS_CHOICE" =~ ^[Yy]$ ]]; then
    INSTALL_ARGS+=(--autostart)
fi

echo ""
read -rs -p "Shared Pairing Password (leave blank to generate random key): " PW1 < "$TTY_IN"
echo ""
if [[ -n "$PW1" ]]; then
    read -rs -p "Confirm Pairing Password: " PW2 < "$TTY_IN"
    echo ""
    if [[ "$PW1" != "$PW2" ]]; then
        echo "Error: Passwords did not match." >&2
        exit 1
    fi
    INSTALL_ARGS+=(--password "$PW1")
fi

echo ""
echo "Installing LanPulse ($ROLE_FLAG)..."
exec bash "$INSTALL_DIR/install.sh" "${INSTALL_ARGS[@]}"
