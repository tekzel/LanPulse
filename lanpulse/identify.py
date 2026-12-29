"""Non-root multi-signal LAN device identification (OUI, NetBIOS, mDNS, rDNS, port/banner)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import html as html_lib
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import time
from typing import Any, Optional
import urllib.parse

from lanpulse.protocol import normalize_mac

DEFAULT_OUI_PATHS = (
    "/usr/share/ieee-data/oui.txt",
    "/usr/share/hwdata/oui.txt",
    "/usr/share/nmap/nmap-mac-prefixes",
)

# Compact built-in fallback for common home/LAN device vendors
BUILTIN_OUI_PREFIXES = {
    "245ebe": "QNAP Systems, Inc.",
    "001132": "Synology Incorporated",
    "9009d0": "Synology Incorporated",
    "b827eb": "Raspberry Pi Foundation",
    "dca632": "Raspberry Pi Trading Ltd",
    "e45f01": "Raspberry Pi Trading Ltd",
    "2cf05d": "Micro-Star Intl Co., Ltd.",
    "b42e99": "Giga-Byte Technology Co.,Ltd.",
    "484d7e": "Dell Inc.",
    "f4ce46": "Hewlett Packard",
    "3c5282": "Hewlett Packard",
    "001b63": "Apple, Inc.",
    "3c22fb": "Apple, Inc.",
    "a483e7": "Apple, Inc.",
    "f099bf": "Apple, Inc.",
    "787b8a": "Apple, Inc.",
    "18b430": "Nest Labs Inc.",
    "44650d": "Amazon Technologies Inc.",
    "f4f5d8": "Google, Inc.",
    "546009": "Google, Inc.",
    "70886b": "Sonos, Inc.",
    "b8e937": "Sonos, Inc.",
    "dc3a5e": "Roku, Inc.",
    "cc6da0": "Roku, Inc.",
    "0018e7": "Cameo Communications, Inc.",
    "e03f49": "ASUSTek COMPUTER INC.",
    "04d4c4": "ASUSTek COMPUTER INC.",
    "b0be76": "TP-Link Corporation Limited",
    "50c7bf": "TP-Link Corporation Limited",
    "28c68e": "NETGEAR",
    "a040a0": "NETGEAR",
    "788a20": "Ubiquiti Inc",
    "f09fc2": "Ubiquiti Inc",
    "008077": "Brother Industries, LTD.",
    "30055c": "Brother Industries, LTD.",
    "000048": "Seiko Epson Corporation",
    "001e8f": "Canon Inc.",
    "240ac4": "Espressif Inc.",
    "30aea4": "Espressif Inc.",
}

DEFAULT_PROBE_PORTS = (
    22,     # SSH
    80,     # HTTP
    443,    # HTTPS
    445,    # SMB
    548,    # AFP (macOS)
    554,    # RTSP (Camera)
    631,    # IPP (Printer)
    3389,   # RDP (Windows/xrdp/krdp)
    5000,   # Synology / Flask / UPnP
    5001,   # Synology HTTPS / alt admin
    5900,   # VNC
    8000,   # HTTP alt / admin
    8006,   # Proxmox VE
    8008,   # Google Cast / Chromecast
    8080,   # HTTP alt / QNAP
    8443,   # HTTPS alt
    9000,   # Portainer / admin HTTP
    9090,   # Cockpit / Prometheus / admin HTTP
    9100,   # Raw JetDirect printer
    62078,  # Apple iOS lockdownd
)

_HTTP_PORTS = (80, 443, 8080, 8443, 5000, 5001, 8000, 8006, 9000, 9090)
_HTTPS_PORTS = (443, 5001, 8006, 8443)
_CORE_RETRY_PORTS = (22, 80, 443, 445, 3389, 5900, 8080, 8443)

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SERVER_RE = re.compile(r"^Server:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_STATUS_RE = re.compile(r"^HTTP/\d(?:\.\d)?\s+(\d{3})\b", re.IGNORECASE)
_LOCATION_RE = re.compile(r"^Location:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_OUI_HEX_RE = re.compile(r"^([0-9A-Fa-f]{2})[-:]([0-9A-Fa-f]{2})[-:]([0-9A-Fa-f]{2})\s+\(hex\)\s+(.+)$")
_NMAP_OUI_RE = re.compile(r"^([0-9A-Fa-f]{6})\s+(.+)$")

_OUI_CACHE_LOCK = threading.Lock()
_OUI_CACHE: Optional[dict[str, str]] = None


def _clean_mac_hex(mac: str) -> str:
    try:
        return normalize_mac(mac).replace(":", "").lower()
    except ValueError:
        return re.sub(r"[^0-9a-fA-F]", "", mac or "").lower()


def is_randomized_mac(mac: str) -> bool:
    """Return True if MAC has the locally-administered unicast bit set (private Wi-Fi MAC)."""
    hex_str = _clean_mac_hex(mac)
    if len(hex_str) < 2:
        return False
    try:
        first_byte = int(hex_str[:2], 16)
    except ValueError:
        return False
    return (first_byte & 0x02) != 0 and (first_byte & 0x01) == 0


def _load_oui_table(paths: tuple[str, ...] = DEFAULT_OUI_PATHS) -> dict[str, str]:
    table: dict[str, str] = {}
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    m = _OUI_HEX_RE.match(stripped)
                    if m:
                        prefix = (m.group(1) + m.group(2) + m.group(3)).lower()
                        vendor = m.group(4).strip()
                        if prefix and vendor and prefix not in table:
                            table[prefix] = vendor
                        continue
                    m2 = _NMAP_OUI_RE.match(stripped)
                    if m2:
                        prefix = m2.group(1).lower()
                        vendor = m2.group(2).strip()
                        if prefix and vendor and prefix not in table:
                            table[prefix] = vendor
            if table:
                break
        except OSError:
            continue
    return table


def lookup_mac_vendor(
    mac: str,
    oui_paths: Optional[tuple[str, ...]] = None,
) -> str:
    """Return IEEE vendor name for a MAC address, or 'Private / Randomized MAC'."""
    hex_str = _clean_mac_hex(mac)
    if len(hex_str) < 6:
        return ""
    prefix = hex_str[:6]

    if oui_paths is not None:
        table = _load_oui_table(oui_paths)
        vendor = table.get(prefix) or BUILTIN_OUI_PREFIXES.get(prefix, "")
    else:
        global _OUI_CACHE
        with _OUI_CACHE_LOCK:
            if _OUI_CACHE is None:
                _OUI_CACHE = _load_oui_table()
            vendor = _OUI_CACHE.get(prefix) or BUILTIN_OUI_PREFIXES.get(prefix, "")

    if vendor:
        return vendor
    if is_randomized_mac(mac):
        return "Private / Randomized MAC"
    return ""


def get_default_gateway() -> str:
    """Return the default IPv4 gateway address (router) from `ip route show default`."""
    try:
        proc = subprocess.run(
            ["ip", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split()
                if "via" in parts:
                    idx = parts.index("via")
                    if idx + 1 < len(parts):
                        return parts[idx + 1]
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def resolve_rdns(ip: str) -> str:
    if not ip:
        return ""
    try:
        host = socket.gethostbyaddr(ip)[0].strip().rstrip(".")
        if host and host != ip and host != "_gateway":
            return host
    except (OSError, socket.herror, socket.gaierror):
        pass
    return ""


def resolve_mdns(ip: str, timeout: float = 0.8) -> str:
    if not ip or not shutil.which("avahi-resolve"):
        return ""
    try:
        proc = subprocess.run(
            ["avahi-resolve", "-a", ip],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = proc.stdout.strip().split()
            if len(parts) >= 2:
                return parts[1].rstrip(".")
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _build_netbios_nbstat_query() -> bytes:
    tx_id = 0x1337
    header = struct.pack("!HHHHHH", tx_id, 0x0000, 1, 0, 0, 0)
    # Encoded wildcard "*" (0x2a padded with NULs to 16 bytes -> 32 bytes)
    encoded_name = b"\x20" + b"CK" + (b"AA" * 15) + b"\x00"
    question = encoded_name + struct.pack("!HH", 0x0021, 0x0001)  # NBSTAT, IN
    return header + question


def parse_netbios_response(data: bytes) -> tuple[str, str]:
    """Parse a NetBIOS NBSTAT response into (hostname, workgroup)."""
    if len(data) < 57:
        return "", ""
    qdcount = struct.unpack("!H", data[4:6])[0]
    offset = 12
    # Skip qdcount question entries (real Windows/Samba/QNAP NBSTAT replies often set qdcount=0)
    for _ in range(qdcount):
        while offset < len(data) and data[offset] != 0:
            length = data[offset]
            if length >= 0xC0:
                offset += 2
                break
            offset += 1 + length
        else:
            offset += 1  # null terminator
        offset += 4  # qtype + qclass

    # Answer header: name ptr/label + type(2) + class(2) + ttl(4) + rdlength(2) + num_names(1)
    if offset >= len(data):
        return "", ""
    if (data[offset] & 0xC0) == 0xC0:
        offset += 2
    else:
        while offset < len(data) and data[offset] != 0:
            offset += 1 + data[offset]
        offset += 1
    offset += 10  # type, class, ttl, rdlength
    if offset >= len(data):
        return "", ""
    num_names = data[offset]
    offset += 1

    hostname = ""
    workgroup = ""
    for _ in range(num_names):
        if offset + 18 > len(data):
            break
        raw_name = data[offset : offset + 15].decode("ascii", errors="ignore").strip()
        suffix = data[offset + 15]
        flags = struct.unpack("!H", data[offset + 16 : offset + 18])[0]
        offset += 18
        is_group = (flags & 0x8000) != 0
        if not raw_name:
            continue
        if is_group and suffix == 0x00 and not workgroup:
            workgroup = raw_name
        elif not is_group and suffix in (0x00, 0x20) and not hostname:
            hostname = raw_name
    return hostname, workgroup


def query_netbios_name(ip: str, timeout: float = 0.6) -> tuple[str, str]:
    """Send a UDP/137 NetBIOS NBSTAT query to discover Windows/Samba/NAS hostname."""
    if not ip:
        return "", ""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        sock.sendto(_build_netbios_nbstat_query(), (ip, 137))
        data, _ = sock.recvfrom(4096)
        return parse_netbios_response(data)
    except OSError:
        return "", ""
    finally:
        sock.close()


_GENERIC_HTTP_TITLES = {
    "400 bad request",
    "401 unauthorized",
    "403 forbidden",
    "404 not found",
    "405 method not allowed",
    "500 internal server error",
    "502 bad gateway",
    "503 service unavailable",
    "301 moved permanently",
    "302 found",
    "moved",
    "redirecting",
    "redirect",
    "error",
}

_ERROR_HTTP_TITLES = {
    "400 bad request",
    "401 unauthorized",
    "403 forbidden",
    "404 not found",
    "405 method not allowed",
    "500 internal server error",
    "502 bad gateway",
    "503 service unavailable",
    "forbidden",
    "not found",
    "access denied",
    "error",
}


def extract_http_title(body: str) -> str:
    m = _TITLE_RE.search(body or "")
    if not m:
        return ""
    raw = re.sub(r"\s+", " ", html_lib.unescape(m.group(1))).strip()
    if raw.lower() in _GENERIC_HTTP_TITLES:
        return ""
    return raw[:100]


def parse_http_response(raw: str) -> dict[str, Any]:
    """Parse raw HTTP response text and validate whether it represents a usable web UI."""
    head, _, body = (raw or "").partition("\r\n\r\n")
    if not head:
        head, _, body = (raw or "").partition("\n\n")
    first_line = head.splitlines()[0].strip() if head else ""
    sm_status = _STATUS_RE.match(first_line)
    status = int(sm_status.group(1)) if sm_status else 0

    sm_server = _SERVER_RE.search(head)
    http_server = sm_server.group(1).strip()[:80] if sm_server else ""
    lm = _LOCATION_RE.search(head)
    location = lm.group(1).strip() if lm else ""

    raw_title_match = _TITLE_RE.search(body or "")
    raw_title_low = (
        re.sub(r"\s+", " ", html_lib.unescape(raw_title_match.group(1))).strip().lower()
        if raw_title_match
        else ""
    )
    http_title = extract_http_title(body)

    if status < 200 or status >= 400:
        is_valid_web = False
    elif 200 <= status < 300:
        is_valid_web = bool(body.strip()) and raw_title_low not in _ERROR_HTTP_TITLES
    else:
        is_valid_web = bool(location)

    return {
        "status": status,
        "http_server": http_server,
        "http_title": http_title,
        "location": location,
        "is_valid_web": is_valid_web,
    }


def _read_http_socket(sock: socket.socket, max_bytes: int = 16384) -> str:
    chunks: list[bytes] = []
    total = 0
    while total < max_bytes:
        try:
            chunk = sock.recv(min(4096, max_bytes - total))
        except OSError:
            break
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks).decode("utf-8", errors="ignore")


def _fetch_http_once(
    ip: str,
    port: int,
    use_https: bool,
    path: str,
    timeout: float,
    existing_sock: Optional[socket.socket] = None,
) -> dict[str, Any]:
    raw_sock = existing_sock
    conn: Optional[socket.socket] = None
    try:
        if raw_sock is None:
            raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            raw_sock.settimeout(timeout)
            raw_sock.connect((ip, port))
        if use_https:
            ctx = ssl._create_unverified_context()
            conn = ctx.wrap_socket(raw_sock, server_hostname=ip)
            raw_sock = None
        else:
            conn = raw_sock
            raw_sock = None
        conn.settimeout(max(timeout, 0.8))
        host_hdr = ip if port in (80, 443) else f"{ip}:{port}"
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            "User-Agent: LanPulse/0.4\r\n"
            "Connection: close\r\n\r\n"
        )
        conn.sendall(req.encode("ascii"))
        return parse_http_response(_read_http_socket(conn))
    except (OSError, ssl.SSLError):
        return {
            "status": 0,
            "http_server": "",
            "http_title": "",
            "location": "",
            "is_valid_web": False,
        }
    finally:
        for s in (conn, raw_sock):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass


def _probe_single_port(ip: str, port: int, timeout: float) -> tuple[int, bool, dict[str, str]]:
    info: dict[str, str] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((ip, port))
        if port == 22:
            try:
                banner = sock.recv(256).decode("utf-8", errors="ignore").strip().splitlines()
                if banner:
                    info["ssh_banner"] = banner[0][:100]
            except OSError:
                pass
        elif port in _HTTP_PORTS:
            use_https = port in _HTTPS_PORTS
            parsed = _fetch_http_once(ip, port, use_https, "/", timeout, existing_sock=sock)
            sock = None  # ownership transferred to _fetch_http_once

            if 300 <= int(parsed["status"]) < 400 and parsed["location"]:
                scheme = "https" if use_https else "http"
                base_url = f"{scheme}://{ip}:{port}/"
                target_url = urllib.parse.urljoin(base_url, parsed["location"])
                parts = urllib.parse.urlsplit(target_url)
                if parts.scheme in ("http", "https") and parts.hostname == ip:
                    red_https = parts.scheme == "https"
                    red_port = parts.port or (443 if red_https else 80)
                    red_path = parts.path or "/"
                    if parts.query:
                        red_path = f"{red_path}?{parts.query}"
                    red_parsed = _fetch_http_once(ip, red_port, red_https, red_path, timeout)
                    if red_parsed["status"] > 0:
                        if red_parsed["http_server"] and not parsed["http_server"]:
                            parsed["http_server"] = red_parsed["http_server"]
                        if red_parsed["http_title"]:
                            parsed["http_title"] = red_parsed["http_title"]
                        parsed["is_valid_web"] = bool(red_parsed["is_valid_web"])

            if parsed["http_server"]:
                info["http_server"] = parsed["http_server"]
            if parsed["http_title"]:
                info["http_title"] = parsed["http_title"]
            if parsed["is_valid_web"]:
                info["web_valid"] = "1"
        return port, True, info
    except OSError:
        return port, False, {}
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def probe_ports_and_banners(
    ip: str,
    ports: tuple[int, ...] = DEFAULT_PROBE_PORTS,
    timeout: float = 0.8,
) -> dict[str, Any]:
    """Probe common LAN TCP ports gently and collect SSH/HTTP metadata."""
    open_ports: list[int] = []
    ssh_banner = ""
    http_title = ""
    http_server = ""
    web_url = ""
    web_candidates: list[tuple[int, str, str, str]] = []

    if not ip:
        return {
            "open_ports": [],
            "ssh_banner": "",
            "http_title": "",
            "http_server": "",
            "web_url": "",
        }

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(ports)))) as pool:
        results = list(pool.map(lambda p: _probe_single_port(ip, p, timeout), ports))

    # Retry core ports sequentially if the initial burst returned nothing (avoids transient drops)
    if not any(is_open for _, is_open, _ in results):
        retry_ports = [p for p in _CORE_RETRY_PORTS if p in ports]
        retry_timeout = max(timeout * 1.5, 1.2)
        results = [_probe_single_port(ip, p, retry_timeout) for p in retry_ports]

    for port, is_open, meta in results:
        if not is_open:
            continue
        open_ports.append(port)
        if meta.get("ssh_banner") and not ssh_banner:
            ssh_banner = meta["ssh_banner"]
        if port in _HTTP_PORTS and meta.get("web_valid") == "1":
            scheme = "https" if port in _HTTPS_PORTS else "http"
            default_p = (port == 80 and scheme == "http") or (port == 443 and scheme == "https")
            url = f"{scheme}://{ip}" if default_p else f"{scheme}://{ip}:{port}"
            web_candidates.append((port, url, meta.get("http_title", ""), meta.get("http_server", "")))

    open_ports.sort()
    # Pick best validated web candidate (prefer one with a title, then standard/admin ports)
    pref = {80: 1, 8080: 2, 443: 3, 8443: 4, 5000: 5, 5001: 6, 8000: 7, 8006: 8, 9000: 9, 9090: 10}
    web_candidates.sort(key=lambda item: (0 if item[2] else 1, pref.get(item[0], 99)))
    if web_candidates:
        _, web_url, http_title, http_server = web_candidates[0]
        if not http_server:
            for _, _, _, srv in web_candidates:
                if srv:
                    http_server = srv
                    break

    return {
        "open_ports": open_ports,
        "ssh_banner": ssh_banner,
        "http_title": http_title,
        "http_server": http_server,
        "web_url": web_url,
    }


def classify_device(
    *,
    ip: str,
    mac: str = "",
    vendor: str = "",
    randomized_mac: bool = False,
    is_gateway: bool = False,
    rdns: str = "",
    netbios_name: str = "",
    mdns_name: str = "",
    open_ports: Optional[list[int]] = None,
    http_title: str = "",
    http_server: str = "",
    ssh_banner: str = "",
) -> tuple[str, str]:
    """Return (device_type, suggested_name) from combined identification signals."""
    ports = set(open_ports or [])
    v_low = vendor.lower()
    t_low = http_title.lower()
    s_low = http_server.lower()
    ssh_low = ssh_banner.lower()

    # Determine device type
    if is_gateway:
        device_type = "Router / Gateway"
    elif any(k in v_low for k in ("qnap", "synology", "asustor", "western digital", "buffalo")) or any(
        k in t_low for k in ("qnap", "qts", "synology", "diskstation", "truenas", "freenas", "openmediavault")
    ):
        device_type = "NAS / Storage"
    elif 631 in ports or 9100 in ports or any(k in v_low for k in ("brother", "canon", "epson", "lexmark")):
        device_type = "Printer"
    elif 62078 in ports:
        device_type = "iPhone / iPad"
    elif 8008 in ports or any(k in v_low for k in ("roku", "sonos", "nvidia shield")) or "chromecast" in t_low:
        device_type = "Smart TV / Media"
    elif 554 in ports or any(k in t_low for k in ("ipcam", "camera", "hikvision", "reolink", "amcrest")):
        device_type = "IP Camera"
    elif 3389 in ports and 445 in ports and "ubuntu" not in ssh_low and "debian" not in ssh_low:
        device_type = "Windows PC"
    elif 548 in ports or ("apple" in v_low and not randomized_mac):
        device_type = "Apple / Mac"
    elif any(k in ssh_low for k in ("ubuntu", "debian", "openssh", "fedora", "arch")) or "raspberry pi" in v_low:
        device_type = "Linux PC"
    elif randomized_mac and not ports:
        device_type = "Phone / Tablet"
    elif 445 in ports and netbios_name:
        device_type = "Windows / Samba PC"
    elif any(k in v_low for k in ("ubiquiti", "netgear", "tp-link", "arris", "cisco", "mikrotik")) or "router" in t_low or "unifi" in t_low:
        device_type = "Network Device"
    elif "nginx" in s_low or "apache" in s_low:
        device_type = "Web / Server Device"
    else:
        device_type = "Unknown Device"

    # Choose best human-friendly name
    mdns_clean = mdns_name[:-6] if mdns_name.endswith(".local") else mdns_name
    suggested_name = ""
    for candidate in (netbios_name, mdns_clean, rdns):
        if candidate and candidate != ip:
            suggested_name = candidate
            break
    if not suggested_name:
        if is_gateway:
            suggested_name = f"Router ({ip})"
        elif http_title and len(http_title) <= 36 and http_title.lower() not in ("welcome", "index", "login"):
            suggested_name = http_title
        elif device_type != "Unknown Device":
            short_vendor = vendor.split(",")[0].split()[0] if vendor and "Private" not in vendor else ""
            if short_vendor and short_vendor.lower() not in device_type.lower():
                suggested_name = f"{short_vendor} {device_type}"
            else:
                suggested_name = device_type
        else:
            suggested_name = ip

    return device_type, suggested_name


@dataclass
class IdentificationResult:
    ip: str
    mac: str = ""
    vendor: str = ""
    randomized_mac: bool = False
    is_gateway: bool = False
    device_type: str = "Unknown Device"
    suggested_name: str = ""
    rdns_name: str = ""
    netbios_name: str = ""
    netbios_workgroup: str = ""
    mdns_name: str = ""
    open_ports: list[int] = field(default_factory=list)
    http_title: str = ""
    http_server: str = ""
    ssh_banner: str = ""
    web_url: str = ""
    identified_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def identify_host(
    ip: str,
    mac: str = "",
    gateway_ip: Optional[str] = None,
    probe_timeout: float = 0.8,
) -> IdentificationResult:
    """Run non-root multi-signal identification against a single LAN IP/MAC."""
    gw = get_default_gateway() if gateway_ip is None else gateway_ip
    is_gateway = bool(ip and gw and ip == gw)
    rand_mac = is_randomized_mac(mac)
    vendor = lookup_mac_vendor(mac) if mac else ""

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_rdns = pool.submit(resolve_rdns, ip)
        f_mdns = pool.submit(resolve_mdns, ip)
        f_nb = pool.submit(query_netbios_name, ip)
        f_ports = pool.submit(probe_ports_and_banners, ip, DEFAULT_PROBE_PORTS, probe_timeout)

        rdns = f_rdns.result()
        mdns = f_mdns.result()
        nb_name, nb_group = f_nb.result()
        port_info = f_ports.result()

    device_type, suggested_name = classify_device(
        ip=ip,
        mac=mac,
        vendor=vendor,
        randomized_mac=rand_mac,
        is_gateway=is_gateway,
        rdns=rdns,
        netbios_name=nb_name,
        mdns_name=mdns,
        open_ports=port_info["open_ports"],
        http_title=port_info["http_title"],
        http_server=port_info["http_server"],
        ssh_banner=port_info["ssh_banner"],
    )

    return IdentificationResult(
        ip=ip,
        mac=mac,
        vendor=vendor,
        randomized_mac=rand_mac,
        is_gateway=is_gateway,
        device_type=device_type,
        suggested_name=suggested_name,
        rdns_name=rdns,
        netbios_name=nb_name,
        netbios_workgroup=nb_group,
        mdns_name=mdns,
        open_ports=port_info["open_ports"],
        http_title=port_info["http_title"],
        http_server=port_info["http_server"],
        ssh_banner=port_info["ssh_banner"],
        web_url=port_info["web_url"],
        identified_at=time.time(),
    )
