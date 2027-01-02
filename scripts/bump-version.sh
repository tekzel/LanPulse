#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
NEW_VER="${1:-}"
DO_TAG=0

if [ "${2:-}" = "--tag" ]; then
    DO_TAG=1
fi

if ! [[ "$NEW_VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "Usage: $0 <MAJOR.MINOR.PATCH> [--tag]" >&2
    exit 1
fi

python3 - "$REPO_DIR" "$NEW_VER" <<'PYEOF'
import json
import re
import sys
from pathlib import Path

repo = Path(sys.argv[1])
ver = sys.argv[2]

init_file = repo / "lanpulse" / "__init__.py"
text = init_file.read_text(encoding="utf-8")
updated, count = re.subn(
    r'__version__\s*=\s*["\'][^"\']+["\']',
    f'__version__ = "{ver}"',
    text,
    count=1,
)
if count != 1:
    raise SystemExit("Failed to update __version__ in lanpulse/__init__.py")
init_file.write_text(updated, encoding="utf-8")

meta_file = repo / "plasmoid" / "org.tekzel.lanpulse.widget" / "metadata.json"
meta = json.loads(meta_file.read_text(encoding="utf-8"))
meta["KPlugin"]["Version"] = ver
meta_file.write_text(json.dumps(meta, indent=4) + "\n", encoding="utf-8")

win_ver_file = repo / "windows" / "internal" / "version" / "version.go"
if win_ver_file.is_file():
    wtext = win_ver_file.read_text(encoding="utf-8")
    wupdated, wcount = re.subn(
        r'(\bVersion\s*=\s*")[^"]+(")',
        rf'\g<1>{ver}\g<2>',
        wtext,
        count=1,
    )
    if wcount != 1:
        raise SystemExit("Failed to update Version in windows/internal/version/version.go")
    win_ver_file.write_text(wupdated, encoding="utf-8")

print(f"Updated version to {ver} in lanpulse/__init__.py, metadata.json, and windows/internal/version/version.go")
PYEOF

if [ "$DO_TAG" -eq 1 ]; then
    cd "$REPO_DIR"
    python3 -m unittest discover -s tests -v
    git add lanpulse/__init__.py plasmoid/org.tekzel.lanpulse.widget/metadata.json windows/internal/version/version.go
    git commit -m "Bump version to v${NEW_VER}"
    git tag -a "v${NEW_VER}" -m "Release v${NEW_VER}"
    echo "Committed and tagged v${NEW_VER}. Run: git push origin main && git push origin v${NEW_VER}"
else
    echo "Next steps:"
    echo "  git add lanpulse/__init__.py plasmoid/org.tekzel.lanpulse.widget/metadata.json windows/internal/version/version.go"
    echo "  git commit -m \"Bump version to v${NEW_VER}\""
    echo "  git tag -a v${NEW_VER} -m \"Release v${NEW_VER}\""
    echo "  git push origin main && git push origin v${NEW_VER}"
fi
