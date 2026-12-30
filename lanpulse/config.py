"""User configuration and atomic peer persistence for LanPulse."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from lanpulse import (
    AGENT_TCP_PORT,
    DEFAULT_POLL_INTERVAL_SEC,
    DEFAULT_SECRET_FILE,
    DEFAULT_SLEEP_DELAY_SEC,
    LOCAL_API_PORT,
    MAX_SLEEP_DELAY_SEC,
    MIN_SLEEP_DELAY_SEC,
    UDP_PORT,
)


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "lanpulse"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "lanpulse"


def config_path() -> Path:
    return config_dir() / "config.json"


def peers_path() -> Path:
    return data_dir() / "peers.json"


def events_path() -> Path:
    return data_dir() / "events.log"


KEY_DERIVATION_SALT = b"LanPulse-Cluster-Key-v1"
KEY_DERIVATION_ITERATIONS = 200_000


def generate_secret() -> str:
    """Generate a cryptographically random 32-byte URL-safe cluster secret."""
    return secrets.token_urlsafe(32)


def derive_secret_from_password(password: str) -> str:
    """Deterministically derive a 256-bit URL-safe cluster key from a pairing password."""
    cleaned = password.strip() if password is not None else ""
    if not cleaned:
        raise ValueError("Pairing password cannot be empty")
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        cleaned.encode("utf-8"),
        KEY_DERIVATION_SALT,
        KEY_DERIVATION_ITERATIONS,
        dklen=32,
    )
    return base64.urlsafe_b64encode(dk).decode("ascii").rstrip("=")


def read_secret_file(path: str = DEFAULT_SECRET_FILE) -> str:
    """Read cluster secret from a file if readable, else return empty string."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _atomic_write_json(path: Path, data: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


@dataclass
class AppConfig:
    role: str = "server"  # "server" | "client"
    cluster_secret: str = ""
    sleep_delay_sec: int = DEFAULT_SLEEP_DELAY_SEC
    confirm_reboot: bool = True
    confirm_shutdown: bool = True
    notify_enabled: bool = True
    notify_pinned_only: bool = True
    notify_on_awake: bool = True
    notify_on_asleep: bool = True
    notify_on_off: bool = True
    notify_on_offline: bool = True
    notify_on_sleep_warning: bool = True
    poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC
    udp_port: int = UDP_PORT
    local_api_port: int = LOCAL_API_PORT
    agent_tcp_port: int = AGENT_TCP_PORT
    terminal_cmd: str = ""
    file_manager_cmd: str = ""
    rdp_cmd: str = ""
    default_ssh_user: str = ""
    ssh_extra_args: str = "-X"
    remmina_colordepth: int = 63
    show_self_in_list: bool = True
    autostart: bool = False
    check_updates_enabled: bool = True
    update_check_interval_hours: int = 6
    skipped_version: str = ""
    secret_file: str = DEFAULT_SECRET_FILE

    def clamp(self) -> None:
        if self.role not in ("server", "client"):
            self.role = "server"
        self.sleep_delay_sec = max(
            MIN_SLEEP_DELAY_SEC, min(MAX_SLEEP_DELAY_SEC, int(self.sleep_delay_sec))
        )
        self.poll_interval_sec = max(5, min(300, int(self.poll_interval_sec)))
        self.update_check_interval_hours = max(
            1, min(168, int(self.update_check_interval_hours))
        )
        if int(self.remmina_colordepth) not in (63, 64, 65, 66, 99, 32, 24):
            self.remmina_colordepth = 63
        else:
            self.remmina_colordepth = int(self.remmina_colordepth)

    def to_dict(self) -> dict[str, Any]:
        self.clamp()
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppConfig":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered)
        cfg.clamp()
        return cfg

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "AppConfig":
        target = path or config_path()
        try:
            with open(target, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                return cls.from_dict(raw)
        except (OSError, json.JSONDecodeError):
            pass
        return cls()

    def save(self, path: Optional[Path] = None) -> None:
        target = path or config_path()
        _atomic_write_json(target, self.to_dict(), mode=0o600)


def load_effective_secret(cfg: AppConfig) -> str:
    """Return user-configured secret, falling back to /etc/lanpulse/secret.key."""
    if cfg.cluster_secret and cfg.cluster_secret.strip():
        return cfg.cluster_secret.strip()
    return read_secret_file(cfg.secret_file)


@dataclass
class PeerStore:
    path: Path = field(default_factory=peers_path)

    def load(self) -> list[dict[str, Any]]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict) and isinstance(raw.get("peers"), list):
                return [item for item in raw["peers"] if isinstance(item, dict)]
            if isinstance(raw, list):
                return [item for item in raw if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def save(self, peers: list[dict[str, Any]]) -> None:
        _atomic_write_json(self.path, {"peers": peers}, mode=0o600)
