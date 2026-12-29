#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SECRET_ARG=""
PASSWORD_ARG=""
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
        --password)
            PASSWORD_ARG="${2:-}"
            shift 2
            ;;
        --password=*)
            PASSWORD_ARG="${1#*=}"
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

derive_key() {
    local pw="$1"
    LANPULSE_PAIR_PASSWORD="$pw" PYTHONPATH="$SCRIPT_DIR" python3 -c '
import os
from lanpulse.config import derive_secret_from_password
print(derive_secret_from_password(os.environ["LANPULSE_PAIR_PASSWORD"]))
'
}

if [ -n "$PASSWORD_ARG" ]; then
    derive_key "$PASSWORD_ARG" > /etc/lanpulse/secret.key
elif [ -n "$SECRET_ARG" ]; then
    printf '%s\n' "$SECRET_ARG" > /etc/lanpulse/secret.key
elif [ ! -f /etc/lanpulse/secret.key ]; then
    if [ -t 0 ]; then
        echo ""
        read -rs -p "Enter a shared Pairing Password (or press Enter to generate a random key): " PW1
        echo ""
        if [ -n "$PW1" ]; then
            read -rs -p "Confirm Pairing Password: " PW2
            echo ""
            if [ "$PW1" != "$PW2" ]; then
                echo "Error: Passwords did not match." >&2
                exit 1
            fi
            derive_key "$PW1" > /etc/lanpulse/secret.key
            echo "Derived 256-bit cluster key from pairing password."
        else
            python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/lanpulse/secret.key
        fi
    else
        python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/lanpulse/secret.key
    fi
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

echo ""
echo "LanPulse agent installed and running!"
echo "  Service:     lanpulse-agent.service"
echo "  Secret file: /etc/lanpulse/secret.key (group: lanpulse, mode: 0640)"
echo ""
echo "To pair another PC using the same pairing password, run:"
echo "  ./install.sh --client --password \"<YOUR_PAIRING_PASSWORD>\""
echo "  (Or enter the same password in Settings -> Pairing & Security.)"
echo ""

if command -v ufw >/dev/null 2>&1 && ufw status | grep -qi "Status: active"; then
    LOCAL_SUBNET="$(ip -o -4 route show scope link 2>/dev/null | awk '!/docker|br-|virbr|veth/ {print $1; exit}' || true)"
    [ -z "$LOCAL_SUBNET" ] && LOCAL_SUBNET="192.168.0.0/16"
    echo "UFW firewall is active! Allow LAN traffic with:"
    echo "  sudo ufw allow from $LOCAL_SUBNET to any port 47555 proto udp"
    echo "  sudo ufw allow from $LOCAL_SUBNET to any port 47557 proto tcp"
fi
if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
    echo "firewalld is active! Allow LAN traffic with:"
    echo "  sudo firewall-cmd --permanent --add-port=47555/udp --add-port=47557/tcp && sudo firewall-cmd --reload"
fi
