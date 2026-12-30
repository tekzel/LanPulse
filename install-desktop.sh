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
PASSWORD_ARG=""
SECRET_ARG=""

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
        --password)
            PASSWORD_ARG="${2:-}"
            shift 2
            ;;
        --password=*)
            PASSWORD_ARG="${1#*=}"
            shift
            ;;
        --secret)
            SECRET_ARG="${2:-}"
            shift 2
            ;;
        --secret=*)
            SECRET_ARG="${1#*=}"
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

CONFIG_UPDATED=0
if [ -n "$ROLE" ] || [ -n "$PASSWORD_ARG" ] || [ -n "$SECRET_ARG" ]; then
    CONFIG_UPDATED=1
    mkdir -p "$CONFIG_DIR/lanpulse"
    LANPULSE_PAIR_PASSWORD="$PASSWORD_ARG" LANPULSE_RAW_SECRET="$SECRET_ARG" PYTHONPATH="$SCRIPT_DIR" python3 - "$CONFIG_DIR/lanpulse/config.json" "$ROLE" <<'PYEOF'
import json, os, sys, tempfile
from pathlib import Path
from lanpulse.config import derive_secret_from_password

cfg_path = Path(sys.argv[1])
role = sys.argv[2]
pw = os.environ.get("LANPULSE_PAIR_PASSWORD", "")
raw_secret = os.environ.get("LANPULSE_RAW_SECRET", "")

data = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except Exception:
        data = {}

if role:
    data["role"] = role
if pw:
    data["cluster_secret"] = derive_secret_from_password(pw)
elif raw_secret:
    data["cluster_secret"] = raw_secret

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
[ -n "$PASSWORD_ARG" ] && echo "  Pairing:   synced password-derived key into config.json"
[ -n "$SECRET_ARG" ] && echo "  Pairing:   synced cluster key into config.json"
echo "  Icon:      $ICON_DIR/${APP_ID}.svg"
echo "  Launcher:  $APPS_DIR/${APP_ID}.desktop"
if [ "$AUTOSTART" -eq 1 ]; then
    echo "  Autostart: $AUTOSTART_DIR/${APP_ID}.desktop"
fi

if [ -x "$SCRIPT_DIR/scripts/cleanup-panel-widgets.sh" ]; then
    "$SCRIPT_DIR/scripts/cleanup-panel-widgets.sh" || true
fi

# Auto-launch (or restart if role/key changed) in current graphical session
if [ "$NO_START" -eq 0 ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
    if curl -fsS --max-time 1 http://127.0.0.1:47556/api/health >/dev/null 2>&1; then
        if [ "$CONFIG_UPDATED" -eq 1 ]; then
            pkill -f "^python3 $SCRIPT_DIR/main.py" 2>/dev/null || true
            sleep 0.8
            nohup python3 "$SCRIPT_DIR/main.py" --minimized >/tmp/lanpulse-tray.log 2>&1 </dev/null &
            echo "  Restarted: LanPulse tray app to apply updated role/pairing key"
        fi
    else
        nohup python3 "$SCRIPT_DIR/main.py" --minimized >/tmp/lanpulse-tray.log 2>&1 </dev/null &
        echo "  Started:   LanPulse tray app in background (/tmp/lanpulse-tray.log)"
    fi
fi
