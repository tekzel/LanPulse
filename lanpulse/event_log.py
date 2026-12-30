"""Thread-safe bounded activity log for LanPulse peer state transitions."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Optional

from lanpulse import STATE_LABELS
from lanpulse.config import events_path

log = logging.getLogger("lanpulse.events")


def format_transition(
    peer: Any,
    old_state: str,
    new_state: str,
    timestamp: Optional[float] = None,
) -> str:
    """Format a peer state transition as a single human-readable activity log line."""
    ts = time.time() if timestamp is None else float(timestamp)
    ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    display_name = str(
        getattr(peer, "display_name", "")
        or getattr(peer, "name", "")
        or getattr(peer, "ip", "")
        or getattr(peer, "id", "unknown")
    ).strip()
    ip = str(getattr(peer, "ip", "") or "").strip()
    target = f"{display_name} ({ip})" if ip and ip != display_name else display_name
    tag = " [pinned]" if bool(getattr(peer, "pinned", False)) else ""
    old_label = STATE_LABELS.get(old_state, old_state.title())
    new_label = STATE_LABELS.get(new_state, new_state.title())
    return f"{ts_str}  {target}{tag}  {old_label} -> {new_label}"


class EventLog:
    """Appends and queries bounded state-transition events on disk."""

    def __init__(self, path: Optional[Path] = None, max_entries: int = 1000) -> None:
        self.path = Path(path) if path is not None else events_path()
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()

    def record_transition(
        self,
        peer: Any,
        old_state: str,
        new_state: str,
        timestamp: Optional[float] = None,
    ) -> str:
        line = format_transition(peer, old_state, new_state, timestamp=timestamp)
        log.info("State change: %s", line)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
                self._trim_locked()
            except OSError as exc:
                log.debug("Failed to write event log %s: %s", self.path, exc)
        return line

    def _trim_locked(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            return
        if len(lines) <= self.max_entries:
            return
        kept = lines[-self.max_entries :]
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(kept) + "\n")
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def read_recent(
        self,
        limit: int = 200,
        *,
        pinned_only: bool = False,
        newest_first: bool = True,
    ) -> list[str]:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                    lines = [ln for ln in fh.read().splitlines() if ln.strip()]
            except OSError:
                return []
        if pinned_only:
            lines = [ln for ln in lines if "[pinned]" in ln]
        if limit > 0:
            lines = lines[-limit:]
        if newest_first:
            lines.reverse()
        return lines

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                try:
                    self.path.write_text("", encoding="utf-8")
                except OSError:
                    pass
