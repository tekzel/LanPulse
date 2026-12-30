"""Local system and network inspection helpers (zero external pip dependencies)."""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
import subprocess
from dataclasses import dataclass
from typing import Optional

from lanpulse.updates import get_pending_updates_cached


@dataclass
class NetInterface:
    name: str
    ip: str
    prefix_len: int
    broadcast: str
    mac: str
    is_wired: bool
    wakeup_enabled: Optional[bool] = None


def get_machine_id() -> str:
    """Return a stable 16-hex-char peer ID derived from /etc/machine-id."""
    for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = fh.read().strip()
                if raw:
                    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        except OSError:
            continue
    fallback = f"{socket.gethostname()}:{get_primary_mac()}"
    return hashlib.sha256(fallback.encode("utf-8")).hexdigest()[:16]


def get_hostname() -> str:
    return socket.gethostname().split(".")[0]


def get_os_pretty_name() -> str:
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return "Linux"


def get_uptime_seconds() -> int:
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as fh:
            first = fh.read().strip().split()[0]
            return int(float(first))
    except (OSError, ValueError, IndexError):
        return 0


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _is_wired_interface(iface: str) -> bool:
    sys_path = f"/sys/class/net/{iface}"
    if not os.path.isdir(sys_path):
        return False
    # Exclude wireless interfaces
    if os.path.exists(f"{sys_path}/wireless") or os.path.exists(f"{sys_path}/phy80211"):
        return False
    # Exclude obvious virtual/bridge/container interfaces
    for prefix in ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "tailscale", "wg"):
        if iface.startswith(prefix):
            return False
    iface_type = _read_text(f"{sys_path}/type")
    return iface_type == "1"


def check_wol_status(iface: str) -> dict[str, object]:
    """Read-only WoL readiness inspection for a network interface."""
    result: dict[str, object] = {
        "interface": iface,
        "is_wired": _is_wired_interface(iface),
        "wakeup_enabled": None,
        "nm_wol": "",
        "ethtool_wol": "",
        "wol_ready": False,
    }
    if not iface:
        return result

    wakeup_raw = _read_text(f"/sys/class/net/{iface}/device/power/wakeup")
    if wakeup_raw in ("enabled", "disabled"):
        result["wakeup_enabled"] = wakeup_raw == "enabled"

    # Check NetworkManager property if nmcli is present
    try:
        proc = subprocess.run(
            ["nmcli", "-g", "GENERAL.CONNECTION", "device", "show", iface],
            capture_output=True,
            text=True,
            timeout=2,
        )
        conn_name = proc.stdout.strip()
        if proc.returncode == 0 and conn_name:
            proc2 = subprocess.run(
                ["nmcli", "-g", "802-3-ethernet.wake-on-lan", "connection", "show", conn_name],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if proc2.returncode == 0:
                result["nm_wol"] = proc2.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass

    nm_wol = str(result["nm_wol"]).lower()
    wakeup_ok = result["wakeup_enabled"] is True
    nm_ok = "magic" in nm_wol
    result["wol_ready"] = bool(result["is_wired"] and (wakeup_ok or nm_ok))
    return result


def get_network_interfaces() -> list[NetInterface]:
    """Return active non-loopback IPv4 interfaces, wired interfaces first."""
    interfaces: list[NetInterface] = []
    try:
        proc = subprocess.run(
            ["ip", "-o", "-4", "addr", "show", "up"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode != 0:
            return interfaces
        line_re = re.compile(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)/(\d+)")
        for line in proc.stdout.splitlines():
            m = line_re.match(line.strip())
            if not m:
                continue
            name, ip_str, prefix_str = m.group(1), m.group(2), m.group(3)
            if name == "lo" or ip_str.startswith("127."):
                continue
            prefix_len = int(prefix_str)
            try:
                net = ipaddress.IPv4Network(f"{ip_str}/{prefix_len}", strict=False)
                broadcast = str(net.broadcast_address)
            except ValueError:
                broadcast = "255.255.255.255"
            mac = _read_text(f"/sys/class/net/{name}/address").lower()
            is_wired = _is_wired_interface(name)
            wakeup_raw = _read_text(f"/sys/class/net/{name}/device/power/wakeup")
            wakeup_ok = (wakeup_raw == "enabled") if wakeup_raw in ("enabled", "disabled") else None
            interfaces.append(
                NetInterface(
                    name=name,
                    ip=ip_str,
                    prefix_len=prefix_len,
                    broadcast=broadcast,
                    mac=mac,
                    is_wired=is_wired,
                    wakeup_enabled=wakeup_ok,
                )
            )
    except (OSError, subprocess.SubprocessError):
        pass

    # Prefer wired Ethernet over Wi-Fi/virtual
    interfaces.sort(key=lambda item: (0 if item.is_wired else 1, item.name))
    return interfaces


def get_primary_interface() -> Optional[NetInterface]:
    ifaces = get_network_interfaces()
    return ifaces[0] if ifaces else None


def get_primary_ip() -> str:
    iface = get_primary_interface()
    return iface.ip if iface else "127.0.0.1"


def get_primary_mac() -> str:
    iface = get_primary_interface()
    return iface.mac if iface else ""


def get_broadcast_addresses() -> list[str]:
    """Collect all active subnet broadcast addresses plus 255.255.255.255."""
    addrs: list[str] = []
    for iface in get_network_interfaces():
        if iface.broadcast and iface.broadcast not in addrs:
            addrs.append(iface.broadcast)
    if "255.255.255.255" not in addrs:
        addrs.append("255.255.255.255")
    return addrs


def get_active_local_networks() -> list[ipaddress.IPv4Network]:
    """Return actual active non-loopback IPv4 interface networks (uncapped for membership checks)."""
    nets: list[ipaddress.IPv4Network] = []
    for iface in get_network_interfaces():
        try:
            net = ipaddress.IPv4Network(f"{iface.ip}/{iface.prefix_len}", strict=False)
        except ValueError:
            continue
        if net not in nets:
            nets.append(net)
    return nets


def get_local_subnets(max_hosts: int = 256) -> list[ipaddress.IPv4Network]:
    """Return local IPv4 networks suitable for bounded discovery sweeps."""
    nets: list[ipaddress.IPv4Network] = []
    for iface in get_network_interfaces():
        if iface.prefix_len < 24:
            # Cap oversized subnets to /24 around interface IP to stay fast
            net = ipaddress.IPv4Network(f"{iface.ip}/24", strict=False)
        else:
            net = ipaddress.IPv4Network(f"{iface.ip}/{iface.prefix_len}", strict=False)
        if net.num_addresses <= max_hosts and net not in nets:
            nets.append(net)
    return nets


def detect_local_services() -> list[str]:
    """Detect locally listening common remote-access ports via /proc/net/tcp{,6}."""
    port_map = {
        22: ("ssh", "sftp"),
        445: ("smb",),
        3389: ("rdp",),
        5900: ("vnc",),
    }
    found: set[str] = set()
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                next(fh, None)  # header
                for line in fh:
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    state = parts[3]
                    if state != "0A":  # TCP_LISTEN
                        continue
                    local_addr = parts[1]
                    if ":" not in local_addr:
                        continue
                    port = int(local_addr.rsplit(":", 1)[1], 16)
                    if port in port_map:
                        found.update(port_map[port])
        except (OSError, ValueError):
            continue
    return sorted(found)


def ping_host(ip: str, timeout: float = 1.0) -> bool:
    """Return True if host responds to a single ICMP ping."""
    if not ip:
        return False
    wait = str(max(1, int(round(timeout))))
    try:
        proc = subprocess.run(
            ["ping", "-c", "1", "-W", wait, ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=max(2.0, timeout + 1.5),
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def read_arp_neighbors() -> list[dict[str, str]]:
    """Read unique IP/MAC entries from `ip neigh` and `/proc/net/arp`."""
    entries: dict[str, dict[str, str]] = {}

    try:
        proc = subprocess.run(
            ["ip", "-4", "neigh", "show"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split()
                if "lladdr" not in parts or not parts:
                    continue
                ip_str = parts[0]
                ll_idx = parts.index("lladdr")
                if ll_idx + 1 >= len(parts):
                    continue
                mac = parts[ll_idx + 1].lower()
                if mac == "00:00:00:00:00:00":
                    continue
                state = parts[-1].upper()
                entries[mac] = {"ip": ip_str, "mac": mac, "state": state}
    except (OSError, subprocess.SubprocessError):
        pass

    try:
        with open("/proc/net/arp", "r", encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                parts = line.split()
                if len(parts) < 4:
                    continue
                ip_str, flags, mac = parts[0], parts[2], parts[3].lower()
                if flags == "0x0" or mac == "00:00:00:00:00:00":
                    continue
                if mac not in entries:
                    entries[mac] = {"ip": ip_str, "mac": mac, "state": "ARP"}
    except OSError:
        pass

    return list(entries.values())


def _is_physical_interface(iface: str) -> bool:
    """Return True for physical Ethernet or Wi-Fi NICs (whether UP or DOWN)."""
    sys_path = f"/sys/class/net/{iface}"
    if not os.path.isdir(sys_path):
        return False
    for prefix in ("lo", "docker", "br-", "veth", "virbr", "tun", "tap", "tailscale", "wg"):
        if iface.startswith(prefix):
            return False
    return _read_text(f"{sys_path}/type") == "1"


def get_all_physical_macs() -> list[str]:
    """Return all physical NIC MAC addresses (wired Ethernet first), even if disconnected."""
    wired: list[str] = []
    wireless: list[str] = []
    try:
        for iface in sorted(os.listdir("/sys/class/net")):
            if not _is_physical_interface(iface):
                continue
            mac = _read_text(f"/sys/class/net/{iface}/address").lower()
            if not mac or mac == "00:00:00:00:00:00":
                continue
            if _is_wired_interface(iface):
                if mac not in wired:
                    wired.append(mac)
            else:
                if mac not in wireless and mac not in wired:
                    wireless.append(mac)
    except OSError:
        pass
    return wired + wireless


def get_all_local_ips() -> list[str]:
    """Return all active non-loopback IPv4 addresses (wired Ethernet first)."""
    ips: list[str] = []
    for iface in get_network_interfaces():
        if iface.ip and iface.ip not in ips:
            ips.append(iface.ip)
    return ips


def get_local_host_info(agent_port: int = 47557) -> dict[str, object]:
    """Build local host descriptor dictionary."""
    primary = get_primary_interface()
    iface_name = primary.name if primary else ""
    wol_info = check_wol_status(iface_name) if iface_name else {"wol_ready": False}
    all_macs = get_all_physical_macs()
    if primary and primary.mac and primary.mac not in all_macs:
        all_macs.insert(0, primary.mac)
    all_ips = get_all_local_ips()
    upd = get_pending_updates_cached()
    return {
        "id": get_machine_id(),
        "name": get_hostname(),
        "ip": primary.ip if primary else "127.0.0.1",
        "mac": primary.mac if primary else "",
        "all_macs": all_macs,
        "all_ips": all_ips,
        "interface": iface_name,
        "is_wired": primary.is_wired if primary else False,
        "wol_enabled": bool(wol_info.get("wol_ready")),
        "wol_details": wol_info,
        "os": get_os_pretty_name(),
        "uptime_sec": get_uptime_seconds(),
        "services": detect_local_services(),
        "agent_port": agent_port,
        "broadcast_addrs": get_broadcast_addresses(),
        "updates_available": upd.updates_available,
        "updates_summary": upd.updates_summary,
        "reboot_required": upd.reboot_required,
    }
