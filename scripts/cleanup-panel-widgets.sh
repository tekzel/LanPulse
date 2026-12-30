#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
FORCE_FLAG="${1:-}"
PYTHONPATH="$REPO_DIR" python3 - "$FORCE_FLAG" <<'PYEOF'
import sys
from lanpulse.updater import cleanup_panel_widgets_once
force = (len(sys.argv) > 1 and sys.argv[1] == "--force")
cleanup_panel_widgets_once(wait_sec=6.0, force=force, emit=print)
PYEOF
