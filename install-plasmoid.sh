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
    if ! kpackagetool6 --type Plasma/Applet --upgrade "$WIDGET_DIR"; then
        kpackagetool6 --type Plasma/Applet --remove "$WIDGET_ID" >/dev/null 2>&1 || true
        kpackagetool6 --type Plasma/Applet --install "$WIDGET_DIR"
    fi
else
    kpackagetool6 --type Plasma/Applet --install "$WIDGET_DIR"
fi
echo "Installed Plasma 6 widget: $WIDGET_ID"

if [ -x "$SCRIPT_DIR/scripts/cleanup-panel-widgets.sh" ]; then
    "$SCRIPT_DIR/scripts/cleanup-panel-widgets.sh" || true
fi

NVIDIA_MISMATCH=0
if command -v nvidia-smi >/dev/null 2>&1; then
    if ! nvidia-smi >/dev/null 2>&1; then
        NVIDIA_MISMATCH=1
    fi
fi

if [ "$NVIDIA_MISMATCH" -eq 1 ]; then
    echo "Skipping Plasma shell reload: nvidia-smi reported a driver/library mismatch (reboot to activate)."
elif command -v systemctl >/dev/null 2>&1 && systemctl --user is-active --quiet plasma-plasmashell.service; then
    systemctl --user restart plasma-plasmashell.service || true
    echo "Reloaded Plasma shell to activate updated widget."
elif command -v plasmashell >/dev/null 2>&1 && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    nohup plasmashell --replace >/dev/null 2>&1 </dev/null &
    echo "Reloaded Plasma shell (--replace) to activate updated widget."
fi

echo "Tip: Right-click your desktop -> Add Widgets -> search 'LanPulse'."
