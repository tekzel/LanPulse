#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WIDGET_DIR="$SCRIPT_DIR/plasmoid/org.tekzel.lanpulse.widget"
WIDGET_ID="org.tekzel.lanpulse.widget"

if ! command -v kpackagetool6 >/dev/null 2>&1; then
    echo "Error: kpackagetool6 not found (KDE Plasma 6 required for panel widget)." >&2
    exit 1
fi

if kpackagetool6 --type Plasma/Applet --show "$WIDGET_ID" >/dev/null 2>&1; then
    kpackagetool6 --type Plasma/Applet --remove "$WIDGET_ID" >/dev/null 2>&1 || true
fi
kpackagetool6 --type Plasma/Applet --install "$WIDGET_DIR"
echo "Installed Plasma 6 widget: $WIDGET_ID"

if command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet plasma-plasmashell.service; then
    systemctl --user restart plasma-plasmashell.service || true
    echo "Reloaded Plasma shell to activate updated widget."
elif command -v plasmashell >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    nohup plasmashell --replace >/dev/null 2>&1 </dev/null &
    echo "Reloaded Plasma shell (--replace) to activate updated widget."
fi

echo "Tip: Right-click your desktop -> Add Widgets -> search 'LanPulse'."
