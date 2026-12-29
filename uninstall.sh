#!/usr/bin/env bash
set -euo pipefail

APP_ID="org.tekzel.lanpulse"
WIDGET_ID="org.tekzel.lanpulse.widget"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"

rm -f "$DATA_DIR/applications/${APP_ID}.desktop"
rm -f "$CONFIG_DIR/autostart/${APP_ID}.desktop"
rm -f "$DATA_DIR/icons/hicolor/scalable/apps/${APP_ID}.svg"
rm -f "$DATA_DIR/icons/hicolor/128x128/apps/${APP_ID}.png"

if command -v kpackagetool6 >/dev/null 2>&1; then
    if kpackagetool6 --type Plasma/Applet --show "$WIDGET_ID" >/dev/null 2>&1; then
        kpackagetool6 --type Plasma/Applet --remove "$WIDGET_ID" || true
    fi
fi

if [ -f /etc/systemd/system/lanpulse-agent.service ]; then
    echo "To also remove the system agent service, run:"
    echo "  sudo systemctl disable --now lanpulse-agent.service"
    echo "  sudo rm -f /etc/systemd/system/lanpulse-agent.service"
    echo "  sudo systemctl daemon-reload"
fi

echo "Removed LanPulse user launcher, icons, and Plasma widget (if installed)."
