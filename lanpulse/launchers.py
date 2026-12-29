"""Desktop quick-launch helpers (SSH terminal, file manager, RDP/VNC)."""

from __future__ import annotations

import configparser
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from typing import Any, Optional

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


def _has_flatpak_remmina() -> bool:
    if not shutil.which("flatpak"):
        return False
    if Path(os.path.expanduser("~/.var/app/org.remmina.Remmina")).is_dir():
        return True
    try:
        res = subprocess.run(
            ["flatpak", "info", "org.remmina.Remmina"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_rdp_client(cfg: AppConfig) -> str:
    if cfg.rdp_cmd.strip():
        return cfg.rdp_cmd.strip()
    found = _find_first(["krdc", "remmina"])
    if found:
        return found
    if _has_flatpak_remmina():
        return "flatpak:org.remmina.Remmina"
    return _find_first(["xdg-open"])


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
    try:
        extra_args = shlex.split(cfg.ssh_extra_args or "")
    except ValueError:
        extra_args = ["-X"]
    base = term.split()[0].rsplit("/", 1)[-1]
    if base == "gnome-terminal":
        return _spawn([term, "--", "ssh", *extra_args, target])
    if base in ("konsole", "xfce4-terminal", "alacritty", "xterm"):
        return _spawn([term, "-e", "ssh", *extra_args, target])
    return _spawn([term, "-e", "ssh", *extra_args, target])


def launch_files(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    fm = detect_file_manager(cfg)
    if not fm:
        return False, "no supported file manager found"
    share_url = str(peer.get("share_url") or "").strip()
    if not share_url:
        services = {str(s).lower() for s in (peer.get("services") or [])}
        if "sftp" in services or "smb" not in services:
            target = _ssh_target(peer, cfg)
            share_url = f"sftp://{target}"
        else:
            share_url = f"smb://{ip}"
    return _spawn([fm, share_url])


def _remmina_search_dirs() -> list[Path]:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))
    return [
        data_home / "remmina",
        Path(os.path.expanduser("~/.var/app/org.remmina.Remmina/data/remmina")),
    ]


def _find_saved_remmina_profile(
    ip: str,
    name: str = "",
    protocol: str = "RDP",
    search_dirs: Optional[list[Path]] = None,
) -> Optional[Path]:
    """Return the first saved Remmina profile matching IP/name and protocol."""
    ip_low = ip.strip().lower()
    name_low = name.strip().lower()
    proto_up = protocol.strip().upper()
    accepted_servers = {ip_low}
    if proto_up == "RDP":
        accepted_servers.add(f"{ip_low}:3389")

    for directory in search_dirs if search_dirs is not None else _remmina_search_dirs():
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.remmina")):
            if path.name.startswith("lanpulse_"):
                continue
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read(path, encoding="utf-8")
            except (configparser.Error, OSError):
                continue
            if not parser.has_section("remmina"):
                continue
            sec = parser["remmina"]
            if sec.get("protocol", "").strip().upper() != proto_up:
                continue
            server_val = sec.get("server", "").strip().lower()
            if server_val in accepted_servers:
                return path
            if name_low and server_val == name_low:
                return path
    return None


def _cleanup_legacy_remmina_cache() -> None:
    legacy_dir = (
        Path(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"))
        / "lanpulse"
        / "remmina"
    )
    if not legacy_dir.is_dir():
        return
    for stale in legacy_dir.glob("*.remmina"):
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass


def _write_generated_remmina_profile(
    peer: dict[str, Any],
    cfg: AppConfig,
    is_flatpak: bool = False,
    profile_dir: Optional[Path] = None,
) -> Path:
    """Write a complete minimal .remmina RDP profile in Remmina's readable directory."""
    if profile_dir is not None:
        base_dir = profile_dir
    elif is_flatpak:
        base_dir = Path(os.path.expanduser("~/.var/app/org.remmina.Remmina/data/remmina"))
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))
        base_dir = data_home / "remmina"
    base_dir.mkdir(parents=True, exist_ok=True)
    raw_id = str(peer.get("id") or peer.get("ip") or "host")
    safe_id = re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw_id)
    profile_path = base_dir / f"lanpulse_{safe_id}.remmina"

    display_name = str(peer.get("display_name") or peer.get("name") or peer.get("ip") or "RDP Host")
    ip = str(peer.get("ip") or "")
    username = str(peer.get("ssh_user") or cfg.default_ssh_user or "").strip()
    colordepth = int(cfg.remmina_colordepth or 32)

    content = (
        "[remmina]\n"
        f"name={display_name}\n"
        "protocol=RDP\n"
        f"server={ip}\n"
        f"username={username}\n"
        "domain=\n"
        "password=\n"
        f"colordepth={colordepth}\n"
        "resolution_mode=2\n"
        "window_width=1280\n"
        "window_height=800\n"
        "window_maximize=0\n"
        "quality=2\n"
        "viewmode=1\n"
        "scale=1\n"
        "smart_sizing=1\n"
        "dynamic_resolution_update=1\n"
        "disableclipboard=0\n"
        "disable_smooth_scaling=0\n"
        "cert_ignore=1\n"
        "ignore-tls-errors=1\n"
    )
    profile_path.write_text(content, encoding="utf-8")
    try:
        os.chmod(profile_path, 0o600)
    except OSError:
        pass
    return profile_path


def launch_rdp(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    client = detect_rdp_client(cfg)
    if not client:
        return False, "no supported RDP/VNC client found"
    is_flatpak = client == "flatpak:org.remmina.Remmina"
    base = client.split()[0].rsplit("/", 1)[-1]
    if is_flatpak or base == "remmina":
        _cleanup_legacy_remmina_cache()
        host_name = str(peer.get("name") or "")
        saved = _find_saved_remmina_profile(ip, host_name, protocol="RDP")
        profile = (
            saved
            if saved is not None
            else _write_generated_remmina_profile(peer, cfg, is_flatpak=is_flatpak)
        )
        if is_flatpak:
            return _spawn(["flatpak", "run", "org.remmina.Remmina", "-c", str(profile)])
        return _spawn([client, "-c", str(profile)])
    return _spawn([client, f"rdp://{ip}"])


def launch_vnc(peer: dict[str, Any], cfg: AppConfig) -> tuple[bool, str]:
    ip = str(peer.get("ip") or "")
    if not ip:
        return False, "peer has no IP address"
    client = detect_rdp_client(cfg)
    if not client:
        return False, "no supported RDP/VNC client found"
    url = f"vnc://{ip}"
    if client == "flatpak:org.remmina.Remmina":
        return _spawn(["flatpak", "run", "org.remmina.Remmina", "-c", url])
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
