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


_SSH_HOLD_SCRIPT = (
    'ssh "$@"; rc=$?; '
    'if [ "$rc" -ne 0 ]; then '
    'printf "\\n[SSH exited with code %d — press Enter to close] " "$rc"; '
    'read -r _; '
    'fi'
)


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
    ssh_cmd = ["sh", "-c", _SSH_HOLD_SCRIPT, "lanpulse-ssh", *extra_args, target]
    base = term.split()[0].rsplit("/", 1)[-1]
    if base == "gnome-terminal":
        return _spawn([term, "--", *ssh_cmd])
    if base == "xfce4-terminal":
        return _spawn([term, "-x", *ssh_cmd])
    if base in ("konsole", "alacritty", "xterm"):
        return _spawn([term, "-e", *ssh_cmd])
    return _spawn([term, "-e", *ssh_cmd])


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
            share_url = f"sftp://{target}/"
        else:
            share_url = f"smb://{ip}/"
    return _spawn([fm, share_url])


def _remmina_search_dirs() -> list[Path]:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))
    return [
        data_home / "remmina",
        Path(os.path.expanduser("~/.var/app/org.remmina.Remmina/data/remmina")),
        Path(os.path.expanduser("~/snap/remmina/current/.local/share/remmina")),
        Path(os.path.expanduser("~/snap/remmina/common/.local/share/remmina")),
        Path(os.path.expanduser("~/.remmina")),
    ]


def _normalize_remmina_server(server_val: str, proto_up: str) -> str:
    s = (server_val or "").strip().lower()
    for scheme in ("rdp://", "vnc://"):
        if s.startswith(scheme):
            s = s[len(scheme) :]
            break
    if "/" in s:
        s = s.split("/", 1)[0]
    default_port = "3389" if proto_up == "RDP" else "5900" if proto_up == "VNC" else ""
    if s.startswith("["):
        end = s.find("]")
        if end != -1:
            host = s[1:end]
            rest = s[end + 1 :]
            if rest == "" or (default_port and rest == f":{default_port}"):
                return host.rstrip(".")
            return s.rstrip(".")
    if default_port and s.endswith(f":{default_port}") and s.count(":") == 1:
        s = s[: -(len(default_port) + 1)]
    return s.rstrip(".")


def _find_saved_remmina_profile(
    ip: str,
    name: str = "",
    protocol: str = "RDP",
    search_dirs: Optional[list[Path]] = None,
    *,
    peer: Optional[dict[str, Any]] = None,
) -> Optional[Path]:
    """Return the best matching saved Remmina profile by IP, hostname/.local, or profile name."""
    proto_up = protocol.strip().upper()
    candidate_ips: set[str] = set()
    if ip and ip.strip():
        candidate_ips.add(ip.strip().lower().rstrip("."))
    if peer:
        for alt_ip in peer.get("alt_ips") or []:
            if isinstance(alt_ip, str) and alt_ip.strip():
                candidate_ips.add(alt_ip.strip().lower().rstrip("."))

    raw_hosts: list[str] = []
    if name and name.strip():
        raw_hosts.append(name.strip())
    if peer:
        for key in ("name", "display_name", "alias", "mdns_name", "netbios_name"):
            val = peer.get(key)
            if isinstance(val, str) and val.strip():
                raw_hosts.append(val.strip())

    candidate_hosts: set[str] = set()
    short_names: set[str] = set()
    for rh in raw_hosts:
        h = rh.lower().rstrip(".")
        if not h or h in candidate_ips:
            continue
        candidate_hosts.add(h)
        base = h[:-6] if h.endswith(".local") else h
        if base and base not in candidate_ips:
            candidate_hosts.add(base)
            candidate_hosts.add(f"{base}.local")
            short_names.add(base)

    ip_match: Optional[Path] = None
    host_match: Optional[Path] = None
    name_match: Optional[Path] = None

    for directory in search_dirs if search_dirs is not None else _remmina_search_dirs():
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.remmina")):
            if path.name.startswith("lanpulse_"):
                continue
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                parser.read_string(text)
            except (configparser.Error, OSError):
                continue
            if not parser.has_section("remmina"):
                continue
            sec = parser["remmina"]
            if sec.get("protocol", "").strip().upper() != proto_up:
                continue
            server_host = _normalize_remmina_server(sec.get("server", ""), proto_up)
            if server_host in candidate_ips and ip_match is None:
                ip_match = path
            elif server_host in candidate_hosts and host_match is None:
                host_match = path
            elif short_names and name_match is None:
                profile_name = sec.get("name", "").strip().lower()
                if any(
                    profile_name == sn
                    or profile_name.startswith(f"{sn} ")
                    or profile_name.startswith(f"{sn}-")
                    for sn in short_names
                ):
                    name_match = path
    return ip_match or host_match or name_match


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


def _generated_remmina_profile_path(
    peer: dict[str, Any],
    is_flatpak: bool = False,
    profile_dir: Optional[Path] = None,
) -> Path:
    if profile_dir is not None:
        base_dir = profile_dir
    elif is_flatpak:
        base_dir = Path(os.path.expanduser("~/.var/app/org.remmina.Remmina/data/remmina"))
    else:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))
        base_dir = data_home / "remmina"
    raw_id = str(peer.get("id") or peer.get("ip") or "host")
    safe_id = re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw_id)
    return base_dir / f"lanpulse_{safe_id}.remmina"


def _write_generated_remmina_profile(
    peer: dict[str, Any],
    cfg: AppConfig,
    is_flatpak: bool = False,
    profile_dir: Optional[Path] = None,
) -> Path:
    """Write a complete minimal .remmina RDP profile in Remmina's readable directory."""
    profile_path = _generated_remmina_profile_path(
        peer, is_flatpak=is_flatpak, profile_dir=profile_dir
    )
    profile_path.parent.mkdir(parents=True, exist_ok=True)

    display_name = str(peer.get("display_name") or peer.get("name") or peer.get("ip") or "RDP Host")
    ip = str(peer.get("ip") or "")
    username = str(peer.get("ssh_user") or cfg.default_ssh_user or "").strip()
    colordepth = int(cfg.remmina_colordepth or 63)

    content = (
        "[remmina]\n"
        f"name={display_name}\n"
        "protocol=RDP\n"
        f"server={ip}\n"
        f"username={username}\n"
        "domain=\n"
        "password=\n"
        "security=\n"
        f"colordepth={colordepth}\n"
        "resolution_mode=2\n"
        "window_width=1280\n"
        "window_height=800\n"
        "window_maximize=0\n"
        "quality=9\n"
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
        saved = _find_saved_remmina_profile(ip, host_name, protocol="RDP", peer=peer)
        if saved is not None:
            stale_gen = _generated_remmina_profile_path(peer, is_flatpak=is_flatpak)
            try:
                stale_gen.unlink(missing_ok=True)
            except OSError:
                pass
            profile = saved
        else:
            profile = _write_generated_remmina_profile(peer, cfg, is_flatpak=is_flatpak)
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
    is_flatpak = client == "flatpak:org.remmina.Remmina"
    base = client.split()[0].rsplit("/", 1)[-1]
    if is_flatpak or base == "remmina":
        saved = _find_saved_remmina_profile(
            ip, str(peer.get("name") or ""), protocol="VNC", peer=peer
        )
        target = str(saved) if saved is not None else url
        if is_flatpak:
            return _spawn(["flatpak", "run", "org.remmina.Remmina", "-c", target])
        return _spawn([client, "-c", target])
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
