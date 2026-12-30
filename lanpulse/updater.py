"""Version check and safe git self-updater for LanPulse (mirrors TekSetup)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.request
from typing import Callable, Optional

from . import APP_ID, WIDGET_ID, __app_name__, __repo_url__, __version__
from .config import data_dir

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REMOTE_INIT_URL = "https://raw.githubusercontent.com/tekzel/LanPulse/main/lanpulse/__init__.py"
_VERSION_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")
PANEL_CLEANUP_MARKER = ".panel_widgets_cleaned_v1"
_REMOVE_PANEL_WIDGETS_JS = (
    'var ps = panels(); '
    'for (var i = 0; i < ps.length; i++) { '
    f'var ws = ps[i].widgets("{WIDGET_ID}"); '
    'for (var j = 0; j < ws.length; j++) { ws[j].remove(); } '
    '}'
)


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str
    repo_url: str = __repo_url__

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class UpdateCheckResult:
    status: str  # "update_available" | "up_to_date" | "offline" | "disabled"
    info: Optional[UpdateInfo] = None
    message: str = ""


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse a semantic version string (e.g. '0.2.0', 'v1.3.2-rc1') into an integer tuple."""
    cleaned = version_str.strip().lstrip("vV")
    parts: list[int] = []
    for seg in cleaned.split("."):
        m = re.match(r"(\d+)", seg.strip())
        if not m:
            break
        parts.append(int(m.group(1)))
    return tuple(parts) if parts else (0,)


def is_newer_version(remote: str, local: str) -> bool:
    """Return True if remote semantic version is strictly greater than local."""
    r_parts = parse_version(remote)
    l_parts = parse_version(local)
    width = max(len(r_parts), len(l_parts))
    r_padded = r_parts + (0,) * (width - len(r_parts))
    l_padded = l_parts + (0,) * (width - len(l_parts))
    return r_padded > l_padded


def extract_version_from_source(source: str) -> Optional[str]:
    """Extract __version__ literal from lanpulse/__init__.py source text."""
    match = _VERSION_RE.search(source)
    return match.group(1).strip() if match else None


def check_for_update_detailed(
    timeout: float = 5.0,
    *,
    current_version: Optional[str] = None,
    remote_url: str = REMOTE_INIT_URL,
    respect_env: bool = True,
) -> UpdateCheckResult:
    """Check GitHub main branch for a newer LanPulse version with detailed status."""
    local_ver = current_version or __version__
    if respect_env and os.environ.get("LANPULSE_NO_UPDATE_CHECK", "").strip().lower() in (
        "1",
        "true",
        "yes",
    ):
        return UpdateCheckResult(
            status="disabled",
            info=None,
            message="Update checks are disabled via LANPULSE_NO_UPDATE_CHECK.",
        )

    try:
        req = urllib.request.Request(
            remote_url,
            headers={
                "User-Agent": f"{__app_name__}/{local_ver} (+{__repo_url__})",
                "Cache-Control": "no-cache",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(16 * 1024).decode("utf-8", errors="replace")
    except Exception as exc:
        return UpdateCheckResult(
            status="offline",
            info=None,
            message=f"Could not check for updates: {exc}",
        )

    remote_ver = extract_version_from_source(body)
    if not remote_ver:
        return UpdateCheckResult(
            status="offline",
            info=None,
            message="Could not determine remote version from GitHub.",
        )

    if is_newer_version(remote_ver, local_ver):
        info = UpdateInfo(current=local_ver, latest=remote_ver, repo_url=__repo_url__)
        return UpdateCheckResult(
            status="update_available",
            info=info,
            message=f"{__app_name__} v{remote_ver} is available (current: v{local_ver}).",
        )

    return UpdateCheckResult(
        status="up_to_date",
        info=None,
        message=f"{__app_name__} v{local_ver} is up to date.",
    )


def check_for_update(
    timeout: float = 5.0,
    *,
    current_version: Optional[str] = None,
    remote_url: str = REMOTE_INIT_URL,
    respect_env: bool = True,
) -> Optional[UpdateInfo]:
    """Return UpdateInfo if a newer version exists on GitHub main, else None."""
    result = check_for_update_detailed(
        timeout=timeout,
        current_version=current_version,
        remote_url=remote_url,
        respect_env=respect_env,
    )
    return result.info


def _run_git(repo_root: str, args: list[str], timeout: int = 60) -> tuple[int, str]:
    res = subprocess.run(
        ["git", "-C", repo_root, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )
    return res.returncode, res.stdout.strip()


def _find_dbus_cli() -> Optional[tuple[str, str]]:
    """Locate a session D-Bus CLI tool suitable for calling PlasmaShell.evaluateScript."""
    for name in ("qdbus6", "qdbus-qt6", "qdbus"):
        path = shutil.which(name)
        if path:
            return "qdbus", path
    gdbus = shutil.which("gdbus")
    if gdbus:
        return "gdbus", gdbus
    return None


def cleanup_panel_widgets_once(
    *,
    data_dir_path: Optional[Path] = None,
    wait_sec: float = 6.0,
    force: bool = False,
    emit: Optional[Callable[[str], None]] = None,
) -> bool:
    """Remove existing LanPulse widget instances from Plasma panels once.

    Targets ``panels()`` only so the Qt system tray icon and any desktop
    wallpaper widgets are left untouched.
    """
    marker = (data_dir_path or data_dir()) / PANEL_CLEANUP_MARKER
    if not force and marker.exists():
        return False

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False

    found = _find_dbus_cli()
    if found is None:
        return False
    kind, cli = found

    if kind == "qdbus":
        cmd = [
            cli,
            "org.kde.plasmashell",
            "/PlasmaShell",
            "org.kde.PlasmaShell.evaluateScript",
            _REMOVE_PANEL_WIDGETS_JS,
        ]
    else:
        cmd = [
            cli,
            "call",
            "--session",
            "--dest",
            "org.kde.plasmashell",
            "--object-path",
            "/PlasmaShell",
            "--method",
            "org.kde.PlasmaShell.evaluateScript",
            _REMOVE_PANEL_WIDGETS_JS,
        ]

    deadline = time.monotonic() + max(0.0, float(wait_sec))
    while True:
        try:
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                try:
                    marker.parent.mkdir(parents=True, exist_ok=True)
                    marker.write_text("cleaned\n", encoding="utf-8")
                except OSError:
                    pass
                if emit is not None:
                    emit(f"Removed legacy {WIDGET_ID} instances from Plasma panel(s).")
                return True
        except (OSError, subprocess.SubprocessError):
            pass

        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def _refresh_local_installs(repo_root: str, emit: Callable[[str], None]) -> bool:
    """Refresh installed Plasma widget / desktop entry and check if system agent is active."""
    root = Path(repo_root)

    # Refresh Plasma 6 widget if installed on this machine (e.g. Altair server role)
    widget_dir = root / "plasmoid" / WIDGET_ID
    if shutil.which("kpackagetool6") and widget_dir.is_dir():
        try:
            check = subprocess.run(
                ["kpackagetool6", "--type", "Plasma/Applet", "--show", WIDGET_ID],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            if check.returncode == 0:
                emit(f"$ kpackagetool6 --type Plasma/Applet --upgrade {widget_dir}")
                up = subprocess.run(
                    ["kpackagetool6", "--type", "Plasma/Applet", "--upgrade", str(widget_dir)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=30,
                )
                if up.stdout.strip():
                    emit(up.stdout.strip())
                if up.returncode != 0:
                    emit(f"$ kpackagetool6 --type Plasma/Applet --remove {WIDGET_ID}")
                    subprocess.run(
                        ["kpackagetool6", "--type", "Plasma/Applet", "--remove", WIDGET_ID],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=30,
                    )
                    emit(f"$ kpackagetool6 --type Plasma/Applet --install {widget_dir}")
                    up = subprocess.run(
                        ["kpackagetool6", "--type", "Plasma/Applet", "--install", str(widget_dir)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        timeout=30,
                    )
                    if up.stdout.strip():
                        emit(up.stdout.strip())
                if up.returncode == 0:
                    cleanup_panel_widgets_once(wait_sec=2.0, emit=emit)
                    reloaded = False
                    if shutil.which("systemctl"):
                        chk_ps = subprocess.run(
                            ["systemctl", "--user", "is-active", "--quiet", "plasma-plasmashell.service"],
                            timeout=5,
                        )
                        if chk_ps.returncode == 0:
                            emit("$ systemctl --user restart plasma-plasmashell.service")
                            subprocess.run(
                                ["systemctl", "--user", "restart", "plasma-plasmashell.service"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                timeout=15,
                            )
                            reloaded = True
                    if (
                        not reloaded
                        and shutil.which("plasmashell")
                        and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
                    ):
                        emit("$ plasmashell --replace &")
                        subprocess.Popen(
                            ["plasmashell", "--replace"],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
        except (OSError, subprocess.SubprocessError) as exc:
            emit(f"[WARN] Could not upgrade Plasma widget: {exc}")

    # Refresh desktop entry / icons if installed
    data_dir = Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))
    desktop_file = data_dir / "applications" / f"{APP_ID}.desktop"
    install_desktop = root / "install-desktop.sh"
    if desktop_file.is_file() and install_desktop.is_file():
        emit(f"$ bash {install_desktop} --no-start")
        try:
            proc = subprocess.run(
                ["bash", str(install_desktop), "--no-start"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=30,
            )
            if proc.stdout.strip():
                emit(proc.stdout.strip())
        except (OSError, subprocess.SubprocessError) as exc:
            emit(f"[WARN] Could not refresh desktop launcher: {exc}")

    # Detect whether lanpulse-agent.service is active so UI can offer to restart it
    agent_restart_needed = False
    if shutil.which("systemctl"):
        try:
            res = subprocess.run(
                ["systemctl", "is-active", "--quiet", "lanpulse-agent.service"],
                timeout=5,
            )
            agent_restart_needed = res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            agent_restart_needed = False
    return agent_restart_needed


def apply_self_update(
    log_cb: Optional[Callable[[str], None]] = None,
    *,
    repo_root: str = REPO_ROOT,
    branch: str = "main",
    refresh_installs: bool = True,
) -> tuple[bool, str, bool]:
    """Safely update a clean LanPulse git checkout from origin/<branch>.

    Returns (ok, message, agent_restart_needed).
    """

    def _emit(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    if not shutil.which("git"):
        return False, "git is not installed.", False

    if not os.path.exists(os.path.join(repo_root, ".git")):
        return (
            False,
            "This LanPulse installation is not a git checkout. Update manually from GitHub.",
            False,
        )

    rc, status_out = _run_git(repo_root, ["status", "--porcelain"])
    if rc != 0:
        return False, f"Could not inspect git status: {status_out}", False
    if status_out:
        return (
            False,
            "Uncommitted local changes detected in LanPulse directory. "
            "Commit or stash your changes before updating.",
            False,
        )

    is_shallow = os.path.isfile(os.path.join(repo_root, ".git", "shallow"))
    fetch_args = ["fetch", "origin", branch]
    if is_shallow:
        fetch_args.extend(["--depth", "1"])

    _emit(f"$ git -C {repo_root} {' '.join(fetch_args)}")
    rc, fetch_out = _run_git(repo_root, fetch_args)
    if fetch_out:
        _emit(fetch_out)
    if rc != 0:
        return False, f"git fetch failed: {fetch_out or f'exit {rc}'}", False

    _emit(f"$ git -C {repo_root} merge --ff-only origin/{branch}")
    rc, merge_out = _run_git(repo_root, ["merge", "--ff-only", f"origin/{branch}"])
    if merge_out:
        _emit(merge_out)
    if rc != 0:
        _emit(f"Fast-forward merge not possible; resetting clean checkout to origin/{branch}...")
        rc, reset_out = _run_git(repo_root, ["reset", "--hard", f"origin/{branch}"])
        if reset_out:
            _emit(reset_out)
        if rc != 0:
            return False, f"git update failed: {reset_out or f'exit {rc}'}", False

    agent_restart_needed = False
    if refresh_installs:
        agent_restart_needed = _refresh_local_installs(repo_root, _emit)

    init_path = os.path.join(repo_root, "lanpulse", "__init__.py")
    new_ver = None
    if os.path.isfile(init_path):
        try:
            with open(init_path, "r", encoding="utf-8", errors="replace") as fh:
                new_ver = extract_version_from_source(fh.read())
        except OSError:
            pass

    if new_ver:
        return True, f"Updated {__app_name__} to v{new_ver}.", agent_restart_needed
    return True, f"Updated {__app_name__} successfully.", agent_restart_needed
