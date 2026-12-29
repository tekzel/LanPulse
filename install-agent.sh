#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SECRET_ARG=""
ENABLE_WOL=0
TARGET_USER="${SUDO_USER:-$USER}"

while [ "$#" -gt 0 ]; do
    case "$1" in
        --secret)
            SECRET_ARG="${2:-}"
            shift 2
            ;;
        --secret=*)
            SECRET_ARG="${1#*=}"
            shift
            ;;
        --enable-wol)
            ENABLE_WOL=1
            shift
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

if [ "$(id -u)" -ne 0 ]; then
    echo "Error: install-agent.sh must be run with sudo or as root." >&2
    exit 1
fi

if ! getent group lanpulse >/dev/null 2>&1; then
    groupadd --system lanpulse
fi

if [ -n "$TARGET_USER" ] && [ "$TARGET_USER" != "root" ]; then
    usermod -aG lanpulse "$TARGET_USER" || true
fi

mkdir -p /etc/lanpulse
chown root:lanpulse /etc/lanpulse
chmod 750 /etc/lanpulse

if [ -n "$SECRET_ARG" ]; then
    printf '%s\n' "$SECRET_ARG" > /etc/lanpulse/secret.key
elif [ ! -f /etc/lanpulse/secret.key ]; then
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/lanpulse/secret.key
fi
chown root:lanpulse /etc/lanpulse/secret.key
chmod 640 /etc/lanpulse/secret.key

# Render systemd unit pointing to this repo path
sed "s|@INSTALL_DIR@|$SCRIPT_DIR|g" "$SCRIPT_DIR/systemd/lanpulse-agent.service" > /etc/systemd/system/lanpulse-agent.service
chmod 644 /etc/systemd/system/lanpulse-agent.service

systemctl daemon-reload
systemctl enable --now lanpulse-agent.service
systemctl restart lanpulse-agent.service

if [ "$ENABLE_WOL" -eq 1 ] && command -v nmcli >/dev/null 2>&1; then
    while IFS=: read -r conn_name conn_type; do
        if [ "$conn_type" = "802-3-ethernet" ]; then
            echo "Enabling Wake-on-LAN (magic) on NetworkManager connection: $conn_name"
            nmcli connection modify "$conn_name" 802-3-ethernet.wake-on-lan magic || true
        fi
    done < <(nmcli -t -f NAME,TYPE connection show)
fi

SECRET_VAL="$(cat /etc/lanpulse/secret.key)"
echo ""
echo "LanPulse agent installed and running!"
echo "  Service:     lanpulse-agent.service"
echo "  Secret file: /etc/lanpulse/secret.key (group: lanpulse, mode: 0640)"
echo "  Cluster Key: $SECRET_VAL"
echo ""
echo "To pair another PC with this cluster key, run:"
echo "  ./install.sh --client --secret \"$SECRET_VAL\""
echo ""

if command -v ufw >/dev/null 2>&1 && ufw status | grep -qi "Status: active"; then
    echo "UFW firewall is active! Allow LAN traffic with:"
    echo "  sudo ufw allow from 10.0.0.0/24 to any port 47555 proto udp"
    echo "  sudo ufw allow from 10.0.0.0/24 to any port 47557 proto tcp"
fi
if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    echo "firewalld is active! Allow LAN traffic with:"
    echo "  sudo firewall-cmd --permanent --add-port=47555/udp --add-port=47557/tcp && sudo firewall-cmd --reload"
fi
