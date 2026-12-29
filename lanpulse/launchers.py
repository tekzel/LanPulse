"""Desktop quick-launch helpers (SSH terminal, file manager, RDP/VNC)."""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

from lanpulse.config import AppConfig


def _find_first(candidates: list[str]) -> str:
    for cmd in candidates:
        if shutil.which(cmd):
            return cmd
    return ""


def detect_terminal(cfg: AppConfig) -> str:
    if cfg.terminal_cmd.strip():
        return cfg.terminal_cmd.strip()
    return _find_first(["konsole", "gnome-terminal", "xfce4-terminal", "alacritty", "xterm"])


def detect_file_manager(cfg: AppConfig) -> str:
    if cfg.file_manager_cmd.strip():
        return cfg.file_manager_cmd.strip()
    return _find_first(["dolphin", "nemo", "nautilus", "thunar", "xdg-open"])


def detect_rdp_client(cfg: AppConfig) -> str:
    if cfg.rdp_cmd.strip():
        return cfg.rdp_cmd.strip()
    return _find_first(["krdc", "remmina", "xdg-open"])


def _spawn(argv: list[str]) -> tuple[bool, str]:
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, f"launched {' '.join(argv)}"
    except OSError as exc:
        return False, f"failed to launch {argv[0]}: {exc}"


def _ssh_target(peer: dict[str, Any], cfg: AppConfig) -> str:
    ip = str(peer.get("ip") or "")
    user = str(peer.get("ssh_user") or cfg.default_ssh_user or "").strip()
    return f"{user}@{ip}" if user else ip


def launch_ssh(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    term = detect_terminal(cfg)
    if not term:
        return False, "no supported terminal emulator found"
    target = _ssh_target(peer, cfg)
    base = term.split()[0].rsplit("/", 1)[-1]
    if base == "gnome-terminal":
        return _spawn([term, "--", "ssh", target])
    if base in ("konsole", "xfce4-terminal", "alacritty", "xterm"):
        return _spawn([term, "-e", "ssh", target])
    return _spawn([term, "-e", "ssh", target])


def launch_files(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    fm = detect_file_manager(cfg)
    if not fm:
        return False, "no supported file manager found"
    share_url = str(peer.get("share_url") or "").strip()
    if not share_url:
        target = _ssh_target(peer, cfg)
        share_url = f"sftp://{target}"
    return _spawn([fm, share_url])


def launch_rdp(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    client = detect_rdp_client(cfg)
    if not client:
        return False, "no supported RDP/VNC client found"
    url = f"rdp://{ip}"
    base = client.split()[0].rsplit("/", 1)[-1]
    if base == "remmina":
        return _spawn([client, "-c", url])
    return _spawn([client, url])


def launch_vnc(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    client = detect_rdp_client(cfg)
    if not client:
        return False, "no supported RDP/VNC client found"
    url = f"vnc://{ip}"
    base = client.split()[0].rsplit("/", 1)[-1]
    if base == "remmina":
        return _spawn([client, "-c", url])
    return _spawn([client, url])


def launch_web(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    url = str(peer.get("web_url") or "").strip()
    if not url:
        ip = str(peer.get("ip") or "")
        if not ip:
            return False, "peer has no web URL or IP address"
        url = f"http://{ip}"
    opener = _find_first(["xdg-open"])
    if not opener:
        return False, "xdg-open not found"
    return _spawn([opener, url])


def launch_action(action: str, peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    mapping = {
        "ssh": launch_ssh,
        "files": launch_files,
        "rdp": launch_rdp,
        "vnc": launch_vnc,
        "web": launch_web,
    }
    fn = mapping.get(action.lower())
    if fn is None:
        return False, f"unknown launch action: {action}"
    return fn(peer, cfg)
