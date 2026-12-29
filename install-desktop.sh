#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="org.tekzel.lanpulse"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
ICON_DIR="$DATA_DIR/icons/hicolor/scalable/apps"
ICON_PNG_DIR="$DATA_DIR/icons/hicolor/128x128/apps"
APPS_DIR="$DATA_DIR/applications"
AUTOSTART_DIR="$CONFIG_DIR/autostart"
AUTOSTART=0
ROLE=""
NO_START=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --autostart)
            AUTOSTART=1
            shift
            ;;
        --no-start)
            NO_START=1
            shift
            ;;
        --role)
            ROLE="${2:-}"
            shift 2
            ;;
        --role=*)
            ROLE="${1#*=}"
            shift
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

if [ -n "$ROLE" ] && [ "$ROLE" != "server" ] && [ "$ROLE" != "client" ]; then
    echo "Error: --role must be 'server' or 'client'." >&2
    exit 1
fi

if [ -n "$ROLE" ]; then
    mkdir -p "$CONFIG_DIR/lanpulse"
    python3 - "$CONFIG_DIR/lanpulse/config.json" "$ROLE" <<'PYEOF'
import json, os, sys, tempfile
from pathlib import Path

cfg_path = Path(sys.argv[1])
role = sys.argv[2]
data = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        data = {}
data["role"] = role
fd, tmp = tempfile.mkstemp(prefix=".config.json.", dir=str(cfg_path.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg_path)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise
PYEOF
fi

mkdir -p "$ICON_DIR" "$ICON_PNG_DIR" "$APPS_DIR"
cp "$SCRIPT_DIR/assets/lanpulse.svg" "$ICON_DIR/${APP_ID}.svg"

QT_QPA_PLATFORM=offscreen python3 - "$SCRIPT_DIR/assets/lanpulse.svg" "$ICON_PNG_DIR/${APP_ID}.png" <<'PYEOF' 2>/dev/null || true
import sys
try:
    from PySide6 import QtWidgets, QtGui
except ImportError:
    from PyQt5 import QtWidgets, QtGui
app = QtWidgets.QApplication([])
ic = QtGui.QIcon(sys.argv[1])
if not ic.isNull():
    ic.pixmap(128, 128).save(sys.argv[2])
PYEOF

cat > "$APPS_DIR/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LanPulse
GenericName=LAN Status Monitor & Wake-on-LAN
Comment=Monitor LAN computers (Awake / Asleep / Off), send Wake-on-LAN, and control power
Exec=python3 "$SCRIPT_DIR/main.py"
Path=$SCRIPT_DIR
Icon=${APP_ID}
Terminal=false
Categories=Network;System;Qt;
StartupNotify=true
StartupWMClass=${APP_ID}
EOF
chmod 644 "$APPS_DIR/${APP_ID}.desktop"

if [ "$AUTOSTART" -eq 1 ]; then
    mkdir -p "$AUTOSTART_DIR"
    cat > "$AUTOSTART_DIR/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=LanPulse
Comment=Start LanPulse minimized to system tray
Exec=python3 "$SCRIPT_DIR/main.py" --minimized
Path=$SCRIPT_DIR
Icon=${APP_ID}
Terminal=false
Categories=Network;System;Qt;
X-KDE-autostart-after=panel
EOF
    chmod 644 "$AUTOSTART_DIR/${APP_ID}.desktop"
fi

rm -f "${XDG_CACHE_HOME:-$HOME/.cache}/icon-cache.kcache" 2>/dev/null || true
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$DATA_DIR/icons/hicolor" >/dev/null 2>&1 || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi

echo "Installed LanPulse desktop tray app:"
[ -n "$ROLE" ] && echo "  Role:      $ROLE"
echo "  Icon:      $ICON_DIR/${APP_ID}.svg"
echo "  Launcher:  $APPS_DIR/${APP_ID}.desktop"
if [ "$AUTOSTART" -eq 1 ]; then
    echo "  Autostart: $AUTOSTART_DIR/${APP_ID}.desktop"
fi

# Auto-launch minimized in current graphical session if not already running
if [ "$NO_START" -eq 0 ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    if ! curl -fsS --max-time 1 http://127.0.0.1:47556/api/health >/dev/null 2>&1; then
        nohup python3 "$SCRIPT_DIR/main.py" --minimized >/tmp/lanpulse-tray.log 2>&1 </dev/null &
        echo "  Started:   LanPulse tray app in background (/tmp/lanpulse-tray.log)"
    fi
fi
