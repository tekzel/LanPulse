#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=""
SECRET=""
ENABLE_WOL=0
AUTOSTART=0

usage() {
    cat <<EOF
Usage: $0 [ROLE] [OPTIONS]

Roles:
  --server         Server setup (Altair): agent + desktop tray app + Plasma 6 panel widget
  --client         Client setup (Ruby/other PCs): agent + desktop tray app (no widget)
  --agent-only     Install only the headless systemd agent
  --desktop-only   Install only the Qt system tray app & launcher
  --plasmoid-only  Install only the KDE Plasma 6 panel widget

Options:
  --secret <KEY>   Pre-shared cluster secret key for pairing PCs
  --enable-wol     Enable NetworkManager Wake-on-LAN (magic) on wired Ethernet profiles
  --autostart      Enable autostart on login (--minimized)
  -h, --help       Show this help
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --server|--client|--agent-only|--desktop-only|--plasmoid-only)
            MODE="$1"
            shift
            ;;
        --secret)
            SECRET="${2:-}"
            shift 2
            ;;
        --secret=*)
            SECRET="${1#*=}"
            shift
            ;;
        --enable-wol)
            ENABLE_WOL=1
            shift
            ;;
        --autostart)
            AUTOSTART=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [ -z "$MODE" ]; then
    usage
    exit 1
fi

DESKTOP_ARGS=()
[ "$AUTOSTART" -eq 1 ] && DESKTOP_ARGS+=(--autostart)

AGENT_ARGS=()
[ -n "$SECRET" ] && AGENT_ARGS+=(--secret "$SECRET")
[ "$ENABLE_WOL" -eq 1 ] && AGENT_ARGS+=(--enable-wol)

run_agent() {
    if [ "$(id -u)" -eq 0 ]; then
        bash "$SCRIPT_DIR/install-agent.sh" "${AGENT_ARGS[@]}"
    else
        sudo bash "$SCRIPT_DIR/install-agent.sh" "${AGENT_ARGS[@]}"
    fi
}

case "$MODE" in
    --server)
        bash "$SCRIPT_DIR/install-desktop.sh" "${DESKTOP_ARGS[@]}"
        bash "$SCRIPT_DIR/install-plasmoid.sh"
        run_agent
        ;;
    --client)
        bash "$SCRIPT_DIR/install-desktop.sh" "${DESKTOP_ARGS[@]}"
        run_agent
        ;;
    --agent-only)
        run_agent
        ;;
    --desktop-only)
        bash "$SCRIPT_DIR/install-desktop.sh" "${DESKTOP_ARGS[@]}"
        ;;
    --plasmoid-only)
        bash "$SCRIPT_DIR/install-plasmoid.sh"
        ;;
esac
