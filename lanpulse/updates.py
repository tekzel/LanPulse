"""Non-blocking cached OS/package pending-update and reboot-required detector."""

from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

CACHE_TTL_SEC = 1800.0  # 30 minutes
REBOOT_REQUIRED_PATH = "/var/run/reboot-required"

_PKG_DB_PATHS = (
    "/var/lib/dpkg/status",
    "/var/lib/apt/lists",
    "/var/lib/flatpak",
    REBOOT_REQUIRED_PATH,
    "/var/lib/rpm/rpmdb.sqlite",
    "/var/lib/pacman/local",
)


@dataclass(frozen=True)
class PendingUpdatesStatus:
    updates_available: int = 0
    updates_summary: str = ""
    reboot_required: bool = False
    checked_at: float = 0.0


def parse_apt_simulate_output(output: str) -> int:
    """Count upgradeable packages from `apt-get -s -o Debug::NoLocking=true dist-upgrade`."""
    count = 0
    for line in (output or "").splitlines():
        if line.startswith("Inst "):
            count += 1
    return count


def parse_flatpak_updates_output(output: str) -> int:
    """Count unique updateable apps from `flatpak remote-ls --updates --columns=application`."""
    apps = {line.strip() for line in (output or "").splitlines() if line.strip()}
    return len(apps)


def parse_dnf_check_update_output(output: str, returncode: int) -> int:
    """Count upgradeable packages from `dnf -q check-update` (exit code 100 means updates exist)."""
    if returncode != 100:
        return 0
    count = 0
    for line in (output or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if low.startswith("obsoleting") or low.startswith("security:"):
            continue
        if len(stripped.split()) >= 3:
            count += 1
    return count


def parse_zypper_lu_output(output: str) -> int:
    """Count upgradeable packages from `zypper -q lu` table output."""
    count = 0
    for line in (output or "").splitlines():
        if line.startswith("v ") or line.startswith("v|"):
            count += 1
    return count


def format_updates_summary(
    counts: list[tuple[str, int]],
    reboot_required: bool = False,
) -> str:
    """Build a concise human-readable tooltip/detail summary for pending updates and reboot."""
    nonzero = [(label, int(cnt)) for label, cnt in counts if int(cnt) > 0]
    total = sum(cnt for _, cnt in nonzero)
    if total > 0:
        noun = "update" if total == 1 else "updates"
        if len(nonzero) == 1:
            breakdown = nonzero[0][0]
        else:
            breakdown = ", ".join(f"{cnt} {label}" for label, cnt in nonzero)
        summary = f"{total} pending {noun} ({breakdown})"
        if reboot_required:
            summary += " · Reboot required"
        return summary
    if reboot_required:
        return "Reboot required to finish applying updates"
    return ""


def _get_pkg_db_signature() -> tuple[float, ...]:
    sig: list[float] = []
    for path in _PKG_DB_PATHS:
        try:
            sig.append(os.path.getmtime(path))
        except OSError:
            sig.append(0.0)
    return tuple(sig)


def _run_cmd(cmd: list[str], timeout: float) -> tuple[int, str]:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return -1, ""


def probe_pending_updates() -> PendingUpdatesStatus:
    """Run non-locking local package-manager checks for pending updates and reboot state."""
    counts: list[tuple[str, int]] = []

    if shutil.which("apt-get"):
        rc, out = _run_cmd(
            ["apt-get", "-s", "-o", "Debug::NoLocking=true", "dist-upgrade"],
            timeout=8.0,
        )
        if rc == 0:
            apt_cnt = parse_apt_simulate_output(out)
            if apt_cnt > 0:
                counts.append(("APT", apt_cnt))
    elif shutil.which("dnf"):
        rc, out = _run_cmd(["dnf", "-q", "check-update"], timeout=10.0)
        dnf_cnt = parse_dnf_check_update_output(out, rc)
        if dnf_cnt > 0:
            counts.append(("DNF", dnf_cnt))
    elif shutil.which("checkupdates"):
        rc, out = _run_cmd(["checkupdates"], timeout=10.0)
        if rc == 0:
            pac_cnt = len([ln for ln in out.splitlines() if ln.strip()])
            if pac_cnt > 0:
                counts.append(("Pacman", pac_cnt))
    elif shutil.which("pacman"):
        rc, out = _run_cmd(["pacman", "-Qu"], timeout=5.0)
        if rc == 0:
            pac_cnt = len([ln for ln in out.splitlines() if ln.strip()])
            if pac_cnt > 0:
                counts.append(("Pacman", pac_cnt))
    elif shutil.which("zypper"):
        rc, out = _run_cmd(["zypper", "-q", "lu"], timeout=10.0)
        if rc == 0:
            zyp_cnt = parse_zypper_lu_output(out)
            if zyp_cnt > 0:
                counts.append(("Zypper", zyp_cnt))

    if shutil.which("flatpak"):
        fp_apps: set[str] = set()
        rc_sys, out_sys = _run_cmd(
            ["flatpak", "remote-ls", "--updates", "--columns=application", "--system"],
            timeout=6.0,
        )
        if rc_sys == 0:
            fp_apps.update(ln.strip() for ln in out_sys.splitlines() if ln.strip())
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            rc_usr, out_usr = _run_cmd(
                ["flatpak", "remote-ls", "--updates", "--columns=application", "--user"],
                timeout=6.0,
            )
            if rc_usr == 0:
                fp_apps.update(ln.strip() for ln in out_usr.splitlines() if ln.strip())
        if fp_apps:
            counts.append(("Flatpak", len(fp_apps)))

    reboot_required = os.path.exists(REBOOT_REQUIRED_PATH)
    total = sum(cnt for _, cnt in counts)
    summary = format_updates_summary(counts, reboot_required=reboot_required)
    return PendingUpdatesStatus(
        updates_available=total,
        updates_summary=summary,
        reboot_required=reboot_required,
        checked_at=time.time(),
    )


class PendingUpdatesCache:
    """Thread-safe non-blocking cache invalidated by TTL or package-database mtimes."""

    def __init__(
        self,
        probe_fn: Callable[[], PendingUpdatesStatus] = probe_pending_updates,
        sig_fn: Callable[[], tuple[float, ...]] = _get_pkg_db_signature,
        clock_fn: Callable[[], float] = time.time,
        ttl_sec: float = CACHE_TTL_SEC,
        reboot_exists_fn: Callable[[], bool] = lambda: os.path.exists(REBOOT_REQUIRED_PATH),
    ) -> None:
        self._probe_fn = probe_fn
        self._sig_fn = sig_fn
        self._clock = clock_fn
        self._ttl_sec = float(ttl_sec)
        self._reboot_exists_fn = reboot_exists_fn

        self._lock = threading.Lock()
        self._status = PendingUpdatesStatus()
        self._has_checked = False
        self._last_checked = 0.0
        self._last_sig: tuple[float, ...] = ()
        self._refreshing = False

    def get(
        self,
        trigger_refresh: bool = True,
        on_updated: Optional[Callable[[PendingUpdatesStatus], None]] = None,
    ) -> PendingUpdatesStatus:
        if os.environ.get("LANPULSE_DISABLE_UPDATE_PROBE", "").strip().lower() in (
            "1",
            "true",
            "yes",
        ):
            return self._status

        now = self._clock()
        sig = self._sig_fn()
        need_refresh = False
        with self._lock:
            current = self._status
            if self._has_checked:
                # Cheap stat check keeps reboot-required immediately accurate
                try:
                    live_rbt = bool(self._reboot_exists_fn())
                except OSError:
                    live_rbt = current.reboot_required
                if live_rbt != current.reboot_required:
                    current = PendingUpdatesStatus(
                        updates_available=current.updates_available,
                        updates_summary=(
                            current.updates_summary.replace(" · Reboot required", "")
                            if not live_rbt
                            else (
                                f"{current.updates_summary} · Reboot required"
                                if current.updates_available > 0
                                and "Reboot required" not in current.updates_summary
                                else (
                                    current.updates_summary
                                    or "Reboot required to finish applying updates"
                                )
                            )
                        ),
                        reboot_required=live_rbt,
                        checked_at=current.checked_at,
                    )
                    if not live_rbt and current.updates_available == 0:
                        current = PendingUpdatesStatus(
                            updates_available=0,
                            updates_summary="",
                            reboot_required=False,
                            checked_at=current.checked_at,
                        )
                    self._status = current

            if (
                not self._has_checked
                or (now - self._last_checked) >= self._ttl_sec
                or sig != self._last_sig
            ):
                need_refresh = True

            start_worker = need_refresh and trigger_refresh and not self._refreshing
            if start_worker:
                self._refreshing = True

        if start_worker:
            def _worker() -> None:
                try:
                    new_status = self._probe_fn()
                    new_sig = self._sig_fn()
                except Exception:
                    with self._lock:
                        self._refreshing = False
                    return
                changed = False
                with self._lock:
                    old = self._status
                    changed = (
                        old.updates_available != new_status.updates_available
                        or old.updates_summary != new_status.updates_summary
                        or old.reboot_required != new_status.reboot_required
                    )
                    self._status = new_status
                    self._has_checked = True
                    self._last_checked = self._clock()
                    self._last_sig = new_sig
                    self._refreshing = False
                if changed and on_updated is not None:
                    try:
                        on_updated(new_status)
                    except Exception:
                        pass

            threading.Thread(target=_worker, daemon=True, name="lanpulse-pkg-check").start()

        return current


_DEFAULT_CACHE = PendingUpdatesCache()


def get_pending_updates_cached(
    trigger_refresh: bool = True,
    on_updated: Optional[Callable[[PendingUpdatesStatus], None]] = None,
) -> PendingUpdatesStatus:
    """Return cached pending OS updates status immediately; refresh asynchronously if stale."""
    return _DEFAULT_CACHE.get(trigger_refresh=trigger_refresh, on_updated=on_updated)
