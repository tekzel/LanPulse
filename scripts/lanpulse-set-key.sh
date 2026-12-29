#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
KEY=""
PASSWORD_MODE=0
PASSWORD_VAL=""

if [ "${1:-}" = "--password" ]; then
    PASSWORD_MODE=1
    PASSWORD_VAL="${2:-}"
    if [ -z "$PASSWORD_VAL" ]; then
        echo "Usage: $0 --password <pairing-password>" >&2
        exit 1
    fi
elif [ "${1:-}" = "--password=" ] || [[ "${1:-}" == --password=* ]]; then
    PASSWORD_MODE=1
    PASSWORD_VAL="${1#--password=}"
    if [ -z "$PASSWORD_VAL" ]; then
        echo "Usage: $0 --password <pairing-password>" >&2
        exit 1
    fi
else
    KEY="${1:-}"
    if [ -z "$KEY" ]; then
        echo "Usage: $0 <cluster-secret-key> | --password <pairing-password>" >&2
        exit 1
    fi
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "This helper must run as root (e.g. via pkexec or sudo)." >&2
    exit 1
fi

if [ "$PASSWORD_MODE" -eq 1 ]; then
    KEY="$(LANPULSE_PAIR_PASSWORD="$PASSWORD_VAL" PYTHONPATH="$REPO_DIR" python3 -c '
import os
from lanpulse.config import derive_secret_from_password
print(derive_secret_from_password(os.environ["LANPULSE_PAIR_PASSWORD"]))
')"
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
