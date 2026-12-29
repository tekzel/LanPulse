#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=""
SECRET=""
PASSWORD=""
ENABLE_WOL=0
AUTOSTART=0
SERVICE_ARGS=()

usage() {
    cat <<EOF
Usage: $0 [ROLE] [OPTIONS]

Roles:
  --server          Server setup (Altair): agent + full tray/dashboard + Plasma 6 desktop widget
  --client          Client setup (Ruby/other PCs): agent + minimal Client Companion tray app
  --agent-only      Install only the headless systemd agent
  --desktop-only    Install only the Qt system tray app & launcher
  --plasmoid-only   Install only the KDE Plasma 6 desktop widget

Options:
  --password <PW>         Seed password to deterministically derive the shared cluster key
  --secret <KEY>          Raw pre-shared cluster secret key (alternative to --password)
  --enable-wol            Enable NetworkManager Wake-on-LAN (magic) on wired Ethernet profiles
  --autostart             Enable autostart on login (--minimized)
  --install-ssh           Install/enable SSH & SFTP (openssh-server) on clients without prompting
  --install-samba, --install-smb
                          Install/enable Samba (SMB file sharing) on clients without prompting
  --install-rdp           Install/enable desktop-appropriate RDP server on clients without prompting
  --install-all-services  Install/enable SSH, Samba, and RDP on clients without prompting
  --skip-services         Skip client SSH/Samba/RDP service checks and prompts
  -h, --help              Show this help
EOF
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --server|--client|--agent-only|--desktop-only|--plasmoid-only)
            MODE="$1"
            shift
            ;;
        --password)
            PASSWORD="${2:-}"
            shift 2
            ;;
        --password=*)
            PASSWORD="${1#*=}"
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
        --install-ssh|--install-samba|--install-smb|--install-rdp|--install-all-services|--skip-services)
            SERVICE_ARGS+=("$1")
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
[ -n "$PASSWORD" ] && DESKTOP_ARGS+=(--password "$PASSWORD")
[ -n "$SECRET" ] && DESKTOP_ARGS+=(--secret "$SECRET")

AGENT_ARGS=()
[ -n "$PASSWORD" ] && AGENT_ARGS+=(--password "$PASSWORD")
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
        run_agent
        bash "$SCRIPT_DIR/install-plasmoid.sh"
        bash "$SCRIPT_DIR/install-desktop.sh" --role server "${DESKTOP_ARGS[@]}"
        ;;
    --client)
        bash "$SCRIPT_DIR/scripts/setup-client-services.sh" "${SERVICE_ARGS[@]}"
        run_agent
        bash "$SCRIPT_DIR/install-desktop.sh" --role client "${DESKTOP_ARGS[@]}"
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
