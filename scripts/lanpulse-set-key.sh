#!/usr/bin/env bash
set -euo pipefail

KEY="${1:-}"
if [ -z "$KEY" ]; then
    echo "Usage: $0 <cluster-secret-key>" >&2
    exit 1
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "This helper must run as root (e.g. via pkexec or sudo)." >&2
    exit 1
fi

if ! getent group lanpulse >/dev/null 2>&1; then
    groupadd --system lanpulse
fi

mkdir -p /etc/lanpulse
chmod 750 /etc/lanpulse
chown root:lanpulse /etc/lanpulse

printf '%s\n' "$KEY" > /etc/lanpulse/secret.key
chown root:lanpulse /etc/lanpulse/secret.key
chmod 640 /etc/lanpulse/secret.key

if systemctl is-active --quiet lanpulse-agent.service; then
    systemctl reload lanpulse-agent.service || systemctl restart lanpulse-agent.service
fi

echo "Updated /etc/lanpulse/secret.key and reloaded lanpulse-agent.service"
