"""Thread-safe 3-state peer monitor engine, WoL controller, and LAN discovery."""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Optional

from lanpulse import (
    AGENT_TCP_PORT,
    HEARTBEAT_TIMEOUT_SEC,
    PROTOCOL_VERSION,
    REBOOTING_TIMEOUT_SEC,
    SLEEP_GRACE_SEC,
    STATE_LABELS,
    WAKING_TIMEOUT_SEC,
)
from lanpulse.config import AppConfig, PeerStore, load_effective_secret
from lanpulse.event_log import EventLog
from lanpulse.identify import IdentificationResult, get_default_gateway, identify_host
from lanpulse.netinfo import (
    get_active_local_networks,
    get_broadcast_addresses,
    get_local_host_info,
    get_local_subnets,
    ping_host,
    read_arp_neighbors,
)
from lanpulse.protocol import (
    broadcast_udp_json,
    normalize_mac,
    send_power_command,
    send_wol,
    verify_signature,
)
from lanpulse.updates import get_pending_updates_cached

log = logging.getLogger("lanpulse.monitor")

UNMANAGED_PURGE_FAILURES = 3
UNMANAGED_OFFLINE_PURGE_FAILURES = 2
SUBNET_PRUNE_INTERVAL_SEC = 30.0
_UNIDENTIFIED_DEVICE_TYPES = frozenset({"", "unknown device", "phone / tablet"})


def classify_peer_group(peer: "PeerRecord") -> str:
    """Classify peer into one of 4 UI tree branches: 'pinned', 'managed', 'identified', 'unidentified'."""
    if peer.pinned:
        return "pinned"
    if peer.managed:
        return "managed"
    if peer.services or peer.web_url or peer.share_url:
        return "identified"
    if peer.alias.strip():
        return "identified"
    if peer.netbios_name or peer.mdns_name or peer.rdns_name or peer.http_title:
        return "identified"
    if peer.device_type.strip().lower() not in _UNIDENTIFIED_DEVICE_TYPES:
        return "identified"
    name_low = peer.name.strip().lower()
    if (
        name_low
        and name_low != peer.ip.strip().lower()
        and name_low != peer.id.strip().lower()
        and name_low not in _UNIDENTIFIED_DEVICE_TYPES
    ):
        return "identified"
    return "unidentified"


def _is_ip_in_networks(ip: str, nets: list[ipaddress.IPv4Network]) -> bool:
    if not ip or not nets:
        return False
    try:
        addr = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        return False
    return any(addr in net for net in nets)


def _peer_id_from_mac(mac: str) -> str:
    cleaned = mac.replace(":", "").lower()
    return f"arp-{cleaned}"


@dataclass
class PeerRecord:
    id: str
    name: str
    ip: str = ""
    mac: str = ""
    alt_macs: list[str] = field(default_factory=list)
    alt_ips: list[str] = field(default_factory=list)
    alias: str = ""
    os_name: str = ""
    uptime_sec: int = 0
    services: list[str] = field(default_factory=list)
    wol_enabled: bool = False
    agent_port: int = AGENT_TCP_PORT
    managed: bool = False
    paired: bool = False
    state: str = "offline"
    prior_state: str = "offline"
    state_changed_at: float = 0.0
    last_seen: float = 0.0
    last_ping_at: float = 0.0
    ping_failures: int = 0
    countdown_until: float = 0.0
    requester: str = ""
    grace_until: float = 0.0
    waking_until: float = 0.0
    rebooting_until: float = 0.0
    ssh_user: str = ""
    share_url: str = ""
    pinned: bool = False
    muted: bool = False
    hidden: bool = False
    is_self: bool = False
    vendor: str = ""
    device_type: str = ""
    open_ports: list[int] = field(default_factory=list)
    http_title: str = ""
    http_server: str = ""
    ssh_banner: str = ""
    netbios_name: str = ""
    mdns_name: str = ""
    rdns_name: str = ""
    web_url: str = ""
    randomized_mac: bool = False
    identified_at: float = 0.0
    updates_available: int = 0
    updates_summary: str = ""
    reboot_required: bool = False

    @property
    def display_name(self) -> str:
        return self.alias.strip() or self.name or self.ip or self.id

    def to_dict(self, now: Optional[float] = None) -> dict[str, Any]:
        current = time.time() if now is None else now
        d = asdict(self)
        d["display_name"] = self.display_name
        d["state_label"] = STATE_LABELS.get(self.state, self.state.title())
        d["device_group"] = classify_peer_group(self)
        d["countdown_remaining"] = (
            max(0, int(round(self.countdown_until - current)))
            if self.state == "sleeping_soon" and self.countdown_until > 0
            else 0
        )
        return d

    def to_persisted_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "alias": self.alias,
            "ip": self.ip,
            "mac": self.mac,
            "alt_macs": self.alt_macs,
            "alt_ips": self.alt_ips,
            "os_name": self.os_name,
            "services": self.services,
            "wol_enabled": self.wol_enabled,
            "agent_port": self.agent_port,
            "managed": self.managed,
            "paired": self.paired,
            "state": self.state if self.state in ("awake", "asleep", "hibernating", "off", "offline") else self.prior_state,
            "prior_state": self.prior_state,
            "state_changed_at": self.state_changed_at,
            "last_seen": self.last_seen,
            "ssh_user": self.ssh_user,
            "share_url": self.share_url,
            "pinned": self.pinned,
            "muted": self.muted,
            "hidden": self.hidden,
            "vendor": self.vendor,
            "device_type": self.device_type,
            "open_ports": self.open_ports,
            "http_title": self.http_title,
            "http_server": self.http_server,
            "ssh_banner": self.ssh_banner,
            "netbios_name": self.netbios_name,
            "mdns_name": self.mdns_name,
            "rdns_name": self.rdns_name,
            "web_url": self.web_url,
            "randomized_mac": self.randomized_mac,
            "identified_at": self.identified_at,
            "updates_available": self.updates_available,
            "updates_summary": self.updates_summary,
            "reboot_required": self.reboot_required,
        }

    @classmethod
    def from_persisted_dict(cls, raw: dict[str, Any]) -> "PeerRecord":
        peer_id = str(raw.get("id") or "").strip()
        if not peer_id:
            raise ValueError("missing peer id")
        return cls(
            id=peer_id,
            name=str(raw.get("name") or peer_id),
            alias=str(raw.get("alias") or ""),
            ip=str(raw.get("ip") or ""),
            mac=str(raw.get("mac") or ""),
            alt_macs=[str(m).lower() for m in (raw.get("alt_macs") or []) if m],
            alt_ips=[str(i) for i in (raw.get("alt_ips") or []) if i],
            os_name=str(raw.get("os_name") or ""),
            services=list(raw.get("services") or []),
            wol_enabled=bool(raw.get("wol_enabled", False)),
            agent_port=int(raw.get("agent_port") or AGENT_TCP_PORT),
            managed=bool(raw.get("managed", False)),
            paired=bool(raw.get("paired", False)),
            state=str(raw.get("state") or "offline"),
            prior_state=str(raw.get("prior_state") or "offline"),
            state_changed_at=float(raw.get("state_changed_at") or 0.0),
            last_seen=float(raw.get("last_seen") or 0.0),
            ssh_user=str(raw.get("ssh_user") or ""),
            share_url=str(raw.get("share_url") or ""),
            pinned=bool(raw.get("pinned", False)),
            muted=bool(raw.get("muted", False)),
            hidden=bool(raw.get("hidden", False)),
            vendor=str(raw.get("vendor") or ""),
            device_type=str(raw.get("device_type") or ""),
            open_ports=[int(p) for p in (raw.get("open_ports") or [])],
            http_title=str(raw.get("http_title") or ""),
            http_server=str(raw.get("http_server") or ""),
            ssh_banner=str(raw.get("ssh_banner") or ""),
            netbios_name=str(raw.get("netbios_name") or ""),
            mdns_name=str(raw.get("mdns_name") or ""),
            rdns_name=str(raw.get("rdns_name") or ""),
            web_url=str(raw.get("web_url") or ""),
            randomized_mac=bool(raw.get("randomized_mac", False)),
            identified_at=float(raw.get("identified_at") or 0.0),
            updates_available=max(0, int(raw.get("updates_available") or 0)),
            updates_summary=str(raw.get("updates_summary") or ""),
            reboot_required=bool(raw.get("reboot_required", False)),
        )


def _bind_udp_socket(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("0.0.0.0", port))
    sock.settimeout(0.5)
    return sock


class LanPulseMonitor:
    """Maintains live state of LanPulse peers and unmanaged LAN devices."""

    def __init__(
        self,
        config: AppConfig,
        store: Optional[PeerStore] = None,
        event_log: Optional[EventLog] = None,
        start_network: bool = True,
        client_mode: Optional[bool] = None,
        ping_fn: Callable[[str], bool] = ping_host,
        wol_fn: Callable[..., int] = send_wol,
        power_fn: Callable[..., dict[str, Any]] = send_power_command,
        clock_fn: Callable[[], float] = time.time,
        broadcast_addrs_fn: Callable[[], list[str]] = get_broadcast_addresses,
        arp_fn: Callable[[], list[dict[str, str]]] = read_arp_neighbors,
        local_subnets_fn: Callable[[], list[ipaddress.IPv4Network]] = get_active_local_networks,
        sweep_subnets_fn: Callable[[], list[ipaddress.IPv4Network]] = get_local_subnets,
    ) -> None:
        self.config = config
        self.client_mode = (config.role == "client") if client_mode is None else bool(client_mode)
        self.store = store if store is not None else PeerStore()
        self.event_log = (
            event_log
            if event_log is not None
            else EventLog(path=self.store.path.parent / "events.log")
        )
        self._ping_fn = ping_fn
        self._wol_fn = wol_fn
        self._power_fn = power_fn
        self._clock = clock_fn
        self._broadcast_addrs_fn = broadcast_addrs_fn
        self._arp_fn = arp_fn
        self._local_subnets_fn = local_subnets_fn
        self._sweep_subnets_fn = sweep_subnets_fn

        self._lock = threading.RLock()
        self._sweep_lock = threading.Lock()
        self._last_subnet_sweep = 0.0
        self._last_subnet_prune = 0.0
        self._session_identified: set[str] = set()
        self._peers: dict[str, PeerRecord] = {}
        self._stop_event = threading.Event()
        self._udp_sock: Optional[socket.socket] = None
        self._threads: list[threading.Thread] = []
        self._dirty_persist = False
        self._last_persist = 0.0

        self.local_info = get_local_host_info(agent_port=config.agent_tcp_port)
        self.self_id = str(self.local_info["id"])

        self._on_peers_changed: list[Callable[[], None]] = []
        self._on_state_transition: list[Callable[[PeerRecord, str, str], None]] = []

        self._load_persisted_peers()
        self._seed_self_peer()
        if not self.client_mode:
            local_nets = self._safe_local_networks()
            with self._lock:
                pruned = self._prune_out_of_subnet_locked(local_nets)
            if pruned > 0:
                self._persist_now()

        if start_network:
            self.start()

    def _safe_local_networks(self) -> list[ipaddress.IPv4Network]:
        try:
            return [n for n in self._local_subnets_fn() if isinstance(n, ipaddress.IPv4Network)]
        except Exception as exc:
            log.debug("local_subnets_fn error: %s", exc)
            return []

    def _prune_out_of_subnet_locked(self, local_nets: list[ipaddress.IPv4Network]) -> int:
        """Remove unmanaged, non-pinned peers whose IP is outside all active local subnets."""
        if not local_nets:
            return 0
        removed = 0
        for pid, p in list(self._peers.items()):
            if (
                not p.managed
                and not p.is_self
                and not p.pinned
                and p.ip
                and not _is_ip_in_networks(p.ip, local_nets)
            ):
                del self._peers[pid]
                self._session_identified.discard(pid)
                self._dirty_persist = True
                removed += 1
            elif p.alt_ips:
                cleaned = [a for a in p.alt_ips if _is_ip_in_networks(a, local_nets)]
                if cleaned != p.alt_ips:
                    p.alt_ips = cleaned
                    self._dirty_persist = True
        return removed

    def add_peers_changed_listener(self, cb: Callable[[], None]) -> None:
        self._on_peers_changed.append(cb)

    def add_state_transition_listener(
        self, cb: Callable[[PeerRecord, str, str], None]
    ) -> None:
        self._on_state_transition.append(cb)

    def _emit_changed(self) -> None:
        for cb in list(self._on_peers_changed):
            try:
                cb()
            except Exception as exc:
                log.debug("peers_changed callback error: %s", exc)

    def _emit_transition(self, peer: PeerRecord, old_state: str, new_state: str) -> None:
        if old_state == new_state:
            return
        # Snapshot copy so listeners see consistent fields
        snap = PeerRecord(**asdict(peer))
        self.event_log.record_transition(snap, old_state, new_state, timestamp=self._clock())
        for cb in list(self._on_state_transition):
            try:
                cb(snap, old_state, new_state)
            except Exception as exc:
                log.debug("state_transition callback error: %s", exc)

    def _load_persisted_peers(self) -> None:
        for raw in self.store.load():
            try:
                peer = PeerRecord.from_persisted_dict(raw)
                peer.is_self = peer.id == self.self_id
                if self.client_mode and not peer.is_self:
                    continue
                self._peers[peer.id] = peer
            except (ValueError, TypeError):
                continue
        with self._lock:
            self._deduplicate_peers_locked()

    def _merge_unique(self, target_list: list[str], items: list[str], exclude: str = "") -> None:
        exc_low = exclude.lower()
        for item in items:
            if not item:
                continue
            low = item.lower()
            if low == exc_low:
                continue
            if not any(existing.lower() == low for existing in target_list):
                target_list.append(item)

    def _peer_concrete_names(self, peer: PeerRecord) -> set[str]:
        names: set[str] = set()
        for cand in (peer.netbios_name, peer.mdns_name, peer.rdns_name, peer.name):
            c = cand.strip().lower()
            if c.endswith(".local"):
                c = c[:-6]
            if not c or c == peer.ip.lower():
                continue
            # Ignore generic classification labels like "phone / tablet"
            if c in (
                "phone / tablet",
                "unknown device",
                "network device",
                "router / gateway",
                "nas / storage",
                "printer",
                "ip camera",
                "smart tv / media",
            ):
                continue
            if c.startswith("router ("):
                continue
            names.add(c)
        return names

    def _deduplicate_peers_locked(self) -> bool:
        """Collapse duplicate unmanaged ARP and reformatted managed peers sharing a MAC."""
        removed = False

        # 0. Collapse duplicate remote managed peers sharing the same physical MAC (e.g. OS reinstall)
        managed_by_mac: dict[str, list[PeerRecord]] = {}
        for mp in list(self._peers.values()):
            if not mp.managed or mp.is_self:
                continue
            for m in {mac.lower() for mac in ([mp.mac] + list(mp.alt_macs)) if mac}:
                managed_by_mac.setdefault(m, []).append(mp)

        for group in managed_by_mac.values():
            alive = [p for p in group if p.id in self._peers]
            # Deduplicate peer objects in the same MAC bucket
            uniq_by_id = {p.id: p for p in alive}
            if len(uniq_by_id) < 2:
                continue
            ordered = sorted(
                uniq_by_id.values(),
                key=lambda p: (
                    0 if p.is_self else 1,
                    0 if p.state == "awake" else (1 if p.state != "offline" else 2),
                    -float(p.last_seen or 0.0),
                ),
            )
            keeper = ordered[0]
            for dup in ordered[1:]:
                if dup.is_self or dup.id == keeper.id or dup.id not in self._peers:
                    continue
                if dup.pinned and not keeper.pinned:
                    keeper.pinned = True
                if dup.alias and not keeper.alias:
                    keeper.alias = dup.alias
                self._merge_unique(keeper.alt_macs, [dup.mac.lower()] + dup.alt_macs, exclude=keeper.mac)
                self._peers.pop(dup.id, None)
                self._session_identified.discard(dup.id)
                removed = True
                self._dirty_persist = True

        managed_peers = [p for p in self._peers.values() if p.managed]

        # 1. Remove unmanaged duplicates matching any managed peer's MACs, IPs, or hostname
        for mp in managed_peers:
            mp_macs = {m.lower() for m in ([mp.mac] + list(mp.alt_macs)) if m}
            mp_ips = {i for i in ([mp.ip] + list(mp.alt_ips)) if i}
            mp_name = mp.name.strip().lower()
            if mp_name.endswith(".local"):
                mp_name = mp_name[:-6]
            for pid in list(self._peers.keys()):
                other = self._peers.get(pid)
                if other is None or other.managed or pid == mp.id:
                    continue
                other_mac = other.mac.lower()
                other_names = self._peer_concrete_names(other)
                mac_match = bool(other_mac and other_mac in mp_macs)
                ip_match = bool(other.ip and other.ip in mp_ips)
                name_match = bool(mp_name and mp_name != mp.ip.lower() and mp_name in other_names)
                if mac_match or ip_match or name_match:
                    self._merge_unique(mp.alt_macs, [other_mac] + other.alt_macs, exclude=mp.mac)
                    self._merge_unique(mp.alt_ips, [other.ip] + other.alt_ips, exclude=mp.ip)
                    if other.alias and not mp.alias:
                        mp.alias = other.alias
                    if other.pinned and not mp.pinned:
                        mp.pinned = True
                    del self._peers[pid]
                    removed = True
                    self._dirty_persist = True

        # 2. Collapse unmanaged dual-NIC peers sharing the same concrete NetBIOS/mDNS hostname
        unmanaged = [p for p in self._peers.values() if not p.managed]
        by_name: dict[str, list[PeerRecord]] = {}
        for up in unmanaged:
            for key_name in (up.netbios_name, up.mdns_name):
                k = key_name.strip().lower()
                if k.endswith(".local"):
                    k = k[:-6]
                if k and k != up.ip.lower():
                    by_name.setdefault(k, []).append(up)
                    break

        for group in by_name.values():
            if len(group) < 2:
                continue
            # Prefer non-randomized MAC, then awake, then more open ports, then lowest IP
            group.sort(
                key=lambda p: (
                    1 if p.randomized_mac else 0,
                    0 if p.state == "awake" else 1,
                    -len(p.open_ports),
                    p.ip,
                )
            )
            keeper = group[0]
            if keeper.id not in self._peers:
                continue
            for dup in group[1:]:
                if dup.id == keeper.id or dup.id not in self._peers:
                    continue
                self._merge_unique(keeper.alt_macs, [dup.mac.lower()] + dup.alt_macs, exclude=keeper.mac)
                self._merge_unique(keeper.alt_ips, [dup.ip] + dup.alt_ips, exclude=keeper.ip)
                del self._peers[dup.id]
                removed = True
                self._dirty_persist = True

        return removed

    def _seed_self_peer(self) -> None:
        now = self._clock()
        info = self.local_info
        with self._lock:
            existing = self._peers.get(self.self_id)
            if existing is None:
                existing = PeerRecord(
                    id=self.self_id,
                    name=str(info["name"]),
                    ip=str(info["ip"]),
                    mac=str(info["mac"]),
                    os_name=str(info["os"]),
                    uptime_sec=int(info["uptime_sec"]),
                    services=list(info["services"]),
                    wol_enabled=bool(info["wol_enabled"]),
                    agent_port=int(info["agent_port"]),
                    managed=True,
                    paired=bool(self.effective_secret()),
                    state="awake",
                    prior_state="awake",
                    state_changed_at=now,
                    last_seen=now,
                    is_self=True,
                    updates_available=max(0, int(info.get("updates_available") or 0)),
                    updates_summary=str(info.get("updates_summary") or ""),
                    reboot_required=bool(info.get("reboot_required", False)),
                )
                self._peers[self.self_id] = existing
            else:
                existing.name = str(info["name"])
                existing.ip = str(info["ip"])
                existing.mac = str(info["mac"]) or existing.mac
                existing.os_name = str(info["os"])
                existing.services = list(info["services"])
                existing.wol_enabled = bool(info["wol_enabled"])
                existing.updates_available = max(0, int(info.get("updates_available") or 0))
                existing.updates_summary = str(info.get("updates_summary") or "")
                existing.reboot_required = bool(info.get("reboot_required", False))
                existing.is_self = True
                if existing.state not in ("sleeping_soon", "asleep", "rebooting", "off"):
                    existing.state = "awake"
                existing.last_seen = now

    def effective_secret(self) -> str:
        return load_effective_secret(self.config)

    def reload_config(self, new_config: AppConfig) -> None:
        old_secret = self.effective_secret()
        with self._lock:
            self.config = new_config
            new_secret = self.effective_secret()
            if self.self_id in self._peers:
                self._peers[self.self_id].paired = bool(new_secret)
            if old_secret != new_secret:
                for p in self._peers.values():
                    if not p.is_self:
                        p.paired = False
        self._emit_changed()
        # Trigger immediate DISCOVER so paired peers re-authenticate right away
        if not self.client_mode and self._threads:
            threading.Thread(
                target=lambda: self.trigger_discovery(sweep_subnet=False),
                daemon=True,
                name="lanpulse-rediscover",
            ).start()

    def _persist_now(self) -> None:
        with self._lock:
            data = [
                p.to_persisted_dict()
                for p in self._peers.values()
                if not p.is_self or p.alias or p.pinned
            ]
            self._dirty_persist = False
            self._last_persist = self._clock()
        try:
            self.store.save(data)
        except OSError as exc:
            log.warning("Failed persisting peers: %s", exc)

    def _set_state(
        self,
        peer: PeerRecord,
        new_state: str,
        now: float,
        notify: bool = True,
    ) -> bool:
        old_state = peer.state
        if old_state == new_state:
            return False
        if old_state in ("awake", "asleep", "hibernating", "off", "offline"):
            peer.prior_state = old_state
        peer.state = new_state
        peer.state_changed_at = now
        self._dirty_persist = True
        if notify:
            self._pending_transitions.append((peer, old_state, new_state))
        return True

    @property
    def _pending_transitions(self) -> list[tuple[PeerRecord, str, str]]:
        if not hasattr(self, "_transitions_buf"):
            self._transitions_buf: list[tuple[PeerRecord, str, str]] = []
        return self._transitions_buf

    def _flush_transitions(self) -> None:
        items = list(self._pending_transitions)
        self._pending_transitions.clear()
        for peer, old_s, new_s in items:
            self._emit_transition(peer, old_s, new_s)

    def handle_packet(self, msg: dict[str, Any], source_ip: str = "") -> bool:
        """Process a parsed UDP JSON envelope from a LanPulse agent."""
        if not isinstance(msg, dict):
            return False
        msg_type = str(msg.get("type") or "")
        if msg_type not in ("HEARTBEAT", "STATE_CHANGE"):
            return False
        peer_id = str(msg.get("id") or "").strip()
        if not peer_id:
            return False
        if self.client_mode and peer_id != self.self_id:
            return False

        now = self._clock()
        secret = self.effective_secret()
        sig_valid = bool(secret) and verify_signature(msg, secret)
        changed = False

        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                # Avoid creating duplicate entry if an ARP peer shares the same MAC
                mac_raw = str(msg.get("mac") or "").lower()
                if mac_raw:
                    dup_key = _peer_id_from_mac(mac_raw)
                    dup = self._peers.pop(dup_key, None)
                    if dup is not None:
                        dup.id = peer_id
                        dup.managed = True
                        peer = dup
                        self._peers[peer_id] = peer
                        changed = True
                if peer is None:
                    peer = PeerRecord(
                        id=peer_id,
                        name=str(msg.get("name") or peer_id),
                        managed=True,
                        is_self=(peer_id == self.self_id),
                        state="awake",
                        prior_state="awake",
                        state_changed_at=now,
                    )
                    self._peers[peer_id] = peer
                    changed = True

            # Security: ignore unsigned/invalid STATE_CHANGE for already-paired peers
            if msg_type == "STATE_CHANGE" and peer.paired and secret and not sig_valid:
                log.warning(
                    "Ignored invalid-signature STATE_CHANGE for paired peer %s",
                    peer.display_name,
                )
                return False

            prev_visible = (
                peer.managed,
                peer.paired,
                peer.name,
                peer.ip,
                peer.mac,
                peer.os_name,
                tuple(peer.services),
                peer.wol_enabled,
                peer.agent_port,
            )

            # Update metadata
            peer.managed = True
            peer.name = str(msg.get("name") or peer.name)
            ip_val = str(msg.get("ip") or source_ip or peer.ip)
            if ip_val:
                peer.ip = ip_val
            mac_val = str(msg.get("mac") or "")
            if mac_val:
                try:
                    peer.mac = normalize_mac(mac_val)
                except ValueError:
                    pass
            if isinstance(msg.get("all_macs"), list):
                norm_macs: list[str] = []
                for rm in msg["all_macs"]:
                    try:
                        norm_macs.append(normalize_mac(str(rm)))
                    except ValueError:
                        continue
                self._merge_unique(peer.alt_macs, norm_macs, exclude=peer.mac)
            if isinstance(msg.get("all_ips"), list):
                ips_clean = [str(ri).strip() for ri in msg["all_ips"] if str(ri).strip()]
                peer.alt_ips = [i for i in dict.fromkeys(ips_clean) if i != peer.ip]
            if self._deduplicate_peers_locked():
                changed = True
            peer.os_name = str(msg.get("os") or peer.os_name)
            peer.uptime_sec = int(msg.get("uptime_sec") or peer.uptime_sec)
            if isinstance(msg.get("services"), list):
                peer.services = [str(s) for s in msg["services"]]
            peer.wol_enabled = bool(msg.get("wol_enabled", peer.wol_enabled))
            peer.agent_port = int(msg.get("agent_port") or peer.agent_port)
            if "updates_available" in msg or "reboot_required" in msg:
                new_upd = max(0, int(msg.get("updates_available") or 0))
                new_sum = str(msg.get("updates_summary") or "")
                new_rbt = bool(msg.get("reboot_required", False))
                if (peer.updates_available, peer.updates_summary, peer.reboot_required) != (
                    new_upd,
                    new_sum,
                    new_rbt,
                ):
                    peer.updates_available = new_upd
                    peer.updates_summary = new_sum
                    peer.reboot_required = new_rbt
                    changed = True
            if sig_valid:
                peer.paired = True
            elif not secret:
                peer.paired = False
            peer.is_self = peer.id == self.self_id
            curr_visible = (
                peer.managed,
                peer.paired,
                peer.name,
                peer.ip,
                peer.mac,
                peer.os_name,
                tuple(peer.services),
                peer.wol_enabled,
                peer.agent_port,
            )
            if curr_visible != prev_visible:
                changed = True
            peer.last_seen = now
            peer.ping_failures = 0

            announced_state = str(msg.get("state") or "awake").lower()
            if msg_type == "HEARTBEAT" and announced_state == "awake":
                peer.countdown_until = 0.0
                peer.requester = ""
                peer.waking_until = 0.0
                peer.rebooting_until = 0.0
                peer.grace_until = 0.0
                if self._set_state(peer, "awake", now):
                    changed = True
            elif announced_state == "sleeping_soon":
                countdown_until = float(msg.get("countdown_until") or (now + 15.0))
                peer.countdown_until = countdown_until
                peer.requester = str(msg.get("requester") or "")
                peer.waking_until = 0.0
                peer.rebooting_until = 0.0
                if self._set_state(peer, "sleeping_soon", now):
                    changed = True
                else:
                    changed = True
            elif announced_state in ("asleep", "hibernating", "off"):
                peer.countdown_until = 0.0
                peer.requester = ""
                peer.waking_until = 0.0
                peer.rebooting_until = 0.0
                peer.grace_until = now + SLEEP_GRACE_SEC
                if self._set_state(peer, announced_state, now):
                    changed = True
            elif announced_state == "rebooting":
                peer.countdown_until = 0.0
                peer.requester = ""
                peer.waking_until = 0.0
                peer.rebooting_until = now + REBOOTING_TIMEOUT_SEC
                peer.grace_until = now + SLEEP_GRACE_SEC
                if self._set_state(peer, "rebooting", now):
                    changed = True

            self._dirty_persist = True

        self._flush_transitions()
        if changed:
            self._emit_changed()
        if self._dirty_persist and (now - self._last_persist > 5.0):
            self._persist_now()
        return True

    def tick(self) -> None:
        """Advance timers and run ping checks for stale/sleeping/unmanaged peers."""
        now = self._clock()
        to_ping: list[tuple[str, str]] = []
        changed = False

        if not self.client_mode and (now - self._last_subnet_prune >= SUBNET_PRUNE_INTERVAL_SEC):
            self._last_subnet_prune = now
            local_nets = self._safe_local_networks()
            with self._lock:
                if self._prune_out_of_subnet_locked(local_nets) > 0:
                    changed = True

        with self._lock:
            for peer in list(self._peers.values()):
                if peer.is_self:
                    # Keep local info fresh
                    upd = get_pending_updates_cached()
                    if (peer.updates_available, peer.updates_summary, peer.reboot_required) != (
                        upd.updates_available,
                        upd.updates_summary,
                        upd.reboot_required,
                    ):
                        peer.updates_available = upd.updates_available
                        peer.updates_summary = upd.updates_summary
                        peer.reboot_required = upd.reboot_required
                        self._dirty_persist = True
                        changed = True
                    if peer.state == "sleeping_soon" and now > peer.countdown_until + SLEEP_GRACE_SEC:
                        peer.countdown_until = 0.0
                        peer.requester = ""
                        if self._set_state(peer, "awake", now):
                            changed = True
                    continue

                if peer.state == "sleeping_soon":
                    if peer.countdown_until > 0 and now >= peer.countdown_until + SLEEP_GRACE_SEC:
                        if peer.ip:
                            to_ping.append((peer.id, peer.ip))
                    continue

                if peer.state == "waking":
                    if peer.waking_until > 0 and now >= peer.waking_until:
                        restore = peer.prior_state if peer.prior_state in ("asleep", "hibernating", "off", "offline") else "offline"
                        peer.waking_until = 0.0
                        if self._set_state(peer, restore, now):
                            changed = True
                    elif peer.ip and (now - peer.last_ping_at >= 2.0):
                        to_ping.append((peer.id, peer.ip))
                    continue

                if peer.state == "rebooting":
                    if peer.rebooting_until > 0 and now >= peer.rebooting_until:
                        peer.rebooting_until = 0.0
                        if self._set_state(peer, "offline", now):
                            changed = True
                    elif peer.ip and now >= peer.grace_until and (now - peer.last_ping_at >= 3.0):
                        to_ping.append((peer.id, peer.ip))
                    continue

                if peer.state == "awake":
                    if peer.managed:
                        if (now - peer.last_seen) > HEARTBEAT_TIMEOUT_SEC:
                            if peer.ip and (now - peer.last_ping_at >= 4.0):
                                to_ping.append((peer.id, peer.ip))
                    else:
                        if peer.ip and (now - peer.last_ping_at >= self.config.poll_interval_sec):
                            to_ping.append((peer.id, peer.ip))
                    continue

                if peer.state in ("asleep", "hibernating", "off", "offline"):
                    if peer.ip and now >= peer.grace_until and (now - peer.last_ping_at >= self.config.poll_interval_sec):
                        to_ping.append((peer.id, peer.ip))

        # Execute pings outside the lock
        ping_results: list[tuple[str, bool]] = []
        for pid, ip in to_ping:
            ok = False
            try:
                ok = bool(self._ping_fn(ip))
            except Exception:
                ok = False
            ping_results.append((pid, ok))

        if ping_results:
            post_now = self._clock()
            with self._lock:
                for pid, ok in ping_results:
                    peer = self._peers.get(pid)
                    if peer is None:
                        continue
                    peer.last_ping_at = post_now
                    if ok:
                        peer.ping_failures = 0
                        peer.last_seen = post_now
                        if peer.state == "sleeping_soon":
                            # Only clear sleeping_soon if timer + grace elapsed
                            if post_now >= peer.countdown_until + SLEEP_GRACE_SEC:
                                peer.countdown_until = 0.0
                                peer.requester = ""
                                if self._set_state(peer, "awake", post_now):
                                    changed = True
                        elif peer.state in ("asleep", "hibernating", "off", "offline", "waking", "rebooting"):
                            if post_now >= peer.grace_until:
                                peer.waking_until = 0.0
                                peer.rebooting_until = 0.0
                                peer.countdown_until = 0.0
                                if self._set_state(peer, "awake", post_now):
                                    changed = True
                    else:
                        peer.ping_failures += 1
                        if peer.state == "sleeping_soon" and post_now >= peer.countdown_until + SLEEP_GRACE_SEC:
                            peer.countdown_until = 0.0
                            peer.requester = ""
                            peer.grace_until = post_now + SLEEP_GRACE_SEC
                            if self._set_state(peer, "asleep", post_now):
                                changed = True
                        elif not peer.managed and not peer.is_self and not peer.pinned:
                            if (
                                (peer.state == "offline" and peer.ping_failures >= UNMANAGED_OFFLINE_PURGE_FAILURES)
                                or peer.ping_failures >= UNMANAGED_PURGE_FAILURES
                            ):
                                self._peers.pop(pid, None)
                                self._session_identified.discard(pid)
                                self._dirty_persist = True
                                changed = True
                            elif peer.state == "awake" and peer.ping_failures >= 2:
                                if self._set_state(peer, "offline", post_now):
                                    changed = True
                        elif peer.state == "awake" and peer.ping_failures >= 2:
                            if self._set_state(peer, "offline", post_now):
                                changed = True

        self._flush_transitions()
        if changed:
            self._emit_changed()
        if self._dirty_persist and (self._clock() - self._last_persist > 10.0):
            self._persist_now()

    def list_peers(
        self,
        include_self: Optional[bool] = None,
        include_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        now = self._clock()
        if self.client_mode:
            with self._lock:
                me = self._peers.get(self.self_id)
                return [me.to_dict(now=now)] if me is not None else []
        show_self = self.config.show_self_in_list if include_self is None else include_self
        group_order = {
            "pinned": 0,
            "managed": 1,
            "identified": 2,
            "unidentified": 3,
        }
        state_order = {
            "sleeping_soon": 0,
            "waking": 1,
            "rebooting": 2,
            "awake": 3,
            "asleep": 4,
            "hibernating": 5,
            "off": 6,
            "offline": 7,
        }
        with self._lock:
            items = [
                p
                for p in self._peers.values()
                if (show_self or not p.is_self) and (include_hidden or not p.hidden)
            ]
            items.sort(
                key=lambda p: (
                    group_order.get(classify_peer_group(p), 9),
                    0 if p.managed else 1,
                    state_order.get(p.state, 9),
                    p.display_name.lower(),
                )
            )
            return [p.to_dict(now=now) for p in items]

    def get_peer(self, peer_id: str) -> Optional[dict[str, Any]]:
        now = self._clock()
        with self._lock:
            p = self._peers.get(peer_id)
            return p.to_dict(now=now) if p else None

    def get_summary(self) -> dict[str, int]:
        counts = {
            "total": 0,
            "awake": 0,
            "sleeping_soon": 0,
            "asleep": 0,
            "hibernating": 0,
            "waking": 0,
            "rebooting": 0,
            "off": 0,
            "offline": 0,
            "hidden": 0,
        }
        for p in self.list_peers(include_hidden=True):
            if p.get("hidden"):
                counts["hidden"] += 1
                continue
            counts["total"] += 1
            st = str(p["state"])
            if st in counts:
                counts[st] += 1
        return counts

    def wake_peer(self, peer_id: str) -> dict[str, Any]:
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return {"ok": False, "error": "peer not found"}
            if not peer.mac:
                return {"ok": False, "error": "peer has no MAC address"}
            mac = peer.mac
            name = peer.display_name

        try:
            addrs = self._broadcast_addrs_fn()
            sent = self._wol_fn(mac, addrs)
        except Exception as exc:
            return {"ok": False, "error": f"WoL failed: {exc}"}

        now = self._clock()
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is not None:
                if peer.state in ("asleep", "hibernating", "off", "offline"):
                    peer.prior_state = peer.state
                peer.waking_until = now + WAKING_TIMEOUT_SEC
                peer.grace_until = 0.0
                peer.countdown_until = 0.0
                self._set_state(peer, "waking", now)
        self._flush_transitions()
        self._emit_changed()
        self._persist_now()
        return {"ok": True, "peer": name, "mac": mac, "packets_sent": sent}

    def sleep_peer(self, peer_id: str, delay_sec: Optional[int] = None) -> dict[str, Any]:
        effective_delay = (
            self.config.sleep_delay_sec if delay_sec is None else max(0, min(300, int(delay_sec)))
        )
        return self.power_peer(peer_id, "suspend", delay_sec=effective_delay)

    def cancel_peer_power(self, peer_id: str) -> dict[str, Any]:
        return self.power_peer(peer_id, "cancel_power", delay_sec=0)

    def reboot_peer(self, peer_id: str) -> dict[str, Any]:
        return self.power_peer(peer_id, "reboot", delay_sec=0)

    def shutdown_peer(self, peer_id: str) -> dict[str, Any]:
        return self.power_peer(peer_id, "poweroff", delay_sec=0)

    def power_peer(
        self, peer_id: str, action: str, delay_sec: int = 0
    ) -> dict[str, Any]:
        secret = self.effective_secret()
        if not secret:
            return {"ok": False, "error": "no cluster secret configured (open Settings -> Pairing)"}
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return {"ok": False, "error": "peer not found"}
            if not peer.managed:
                return {"ok": False, "error": "peer does not run lanpulse-agent"}
            ip = peer.ip
            port = peer.agent_port
            target_id = peer.id

        resp = self._power_fn(
            ip=ip,
            port=port,
            target_id=target_id,
            action=action,
            secret=secret,
            delay_sec=delay_sec,
            requester=str(self.local_info.get("name") or ""),
        )
        if not resp.get("ok"):
            return resp

        now = self._clock()
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is not None:
                if action == "suspend" and delay_sec > 0:
                    peer.countdown_until = float(resp.get("countdown_until") or (now + delay_sec))
                    peer.requester = str(self.local_info.get("name") or "")
                    self._set_state(peer, "sleeping_soon", now)
                elif action == "suspend":
                    peer.countdown_until = 0.0
                    peer.grace_until = now + SLEEP_GRACE_SEC
                    self._set_state(peer, "asleep", now)
                elif action == "cancel_power":
                    peer.countdown_until = 0.0
                    peer.requester = ""
                    self._set_state(peer, "awake", now)
                elif action == "reboot":
                    peer.countdown_until = 0.0
                    peer.rebooting_until = now + REBOOTING_TIMEOUT_SEC
                    peer.grace_until = now + SLEEP_GRACE_SEC
                    self._set_state(peer, "rebooting", now)
                elif action == "poweroff":
                    peer.countdown_until = 0.0
                    peer.grace_until = now + SLEEP_GRACE_SEC
                    self._set_state(peer, "off", now)
        self._flush_transitions()
        self._emit_changed()
        self._persist_now()
        return resp

    def trigger_discovery(self, sweep_subnet: bool = False) -> dict[str, Any]:
        """Broadcast DISCOVER to agents and (in server mode) import reachable ARP neighbors."""
        addrs = self._broadcast_addrs_fn()
        probe = {
            "v": PROTOCOL_VERSION,
            "type": "DISCOVER",
            "from_id": self.self_id,
            "ts": int(self._clock()),
        }
        broadcast_udp_json(probe, self.config.udp_port, addrs, repeats=2, delay_sec=0.05)

        if self.client_mode:
            return {"ok": True, "imported_arp": 0, "broadcast_addrs": addrs}

        if sweep_subnet:
            if not self._sweep_lock.acquire(blocking=False):
                return {"ok": True, "already_scanning": True, "broadcast_addrs": addrs}
        try:
            local_nets = self._safe_local_networks()
            try:
                refreshed_info = get_local_host_info(agent_port=self.config.agent_tcp_port)
            except Exception:
                refreshed_info = None
            if refreshed_info and refreshed_info.get("ip") and refreshed_info.get("ip") != "127.0.0.1":
                self.local_info = refreshed_info
                with self._lock:
                    me = self._peers.get(self.self_id)
                    if me is not None:
                        me.ip = str(refreshed_info["ip"])
                        if refreshed_info.get("mac"):
                            me.mac = str(refreshed_info["mac"])
                        if isinstance(refreshed_info.get("services"), list):
                            me.services = list(refreshed_info["services"])
                        me.wol_enabled = bool(refreshed_info.get("wol_enabled", me.wol_enabled))
                        me.updates_available = max(0, int(refreshed_info.get("updates_available") or 0))
                        me.updates_summary = str(refreshed_info.get("updates_summary") or "")
                        me.reboot_required = bool(refreshed_info.get("reboot_required", False))

            responded_ips: set[str] = set()
            swept_nets: list[ipaddress.IPv4Network] = []
            if sweep_subnet:
                self._last_subnet_sweep = self._clock()
                try:
                    swept_nets = [
                        n for n in self._sweep_subnets_fn() if isinstance(n, ipaddress.IPv4Network)
                    ]
                except Exception as exc:
                    log.debug("sweep_subnets_fn error: %s", exc)
                    swept_nets = []
                hosts: list[str] = []
                for net in swept_nets:
                    for host in net.hosts():
                        hosts.append(str(host))
                if hosts:
                    targets = hosts[:254]
                    with ThreadPoolExecutor(max_workers=64) as pool:
                        results = list(pool.map(lambda ip: (ip, bool(self._ping_fn(ip))), targets))
                    responded_ips = {ip for ip, ok in results if ok}

            imported_ids: list[str] = []
            migrated_ids: list[str] = []
            now = self._clock()
            local_macs = {
                m.lower()
                for m in ([str(self.local_info.get("mac") or "")] + list(self.local_info.get("all_macs") or []))
                if m
            }
            local_ips = {
                str(i)
                for i in ([str(self.local_info.get("ip") or "")] + list(self.local_info.get("all_ips") or []))
                if i
            }
            neighbors = self._arp_fn()
            active_arp_ips = {
                e.get("ip", "")
                for e in neighbors
                if e.get("ip") and str(e.get("state") or "").upper() in ("REACHABLE", "DELAY", "PROBE")
            }
            changed_existing = False
            with self._lock:
                # Migrate any existing unmanaged peer whose MAC now appears at a reachable IP
                # BEFORE out-of-subnet pruning so aliases/metadata survive subnet changes.
                unmanaged_by_mac_pre = {
                    p.mac.lower(): p
                    for p in self._peers.values()
                    if not p.managed and p.mac
                }
                ip_only_pre = {
                    p.ip: p
                    for p in self._peers.values()
                    if not p.managed and not p.mac and p.ip and p.id.startswith("ip-")
                }
                for entry in neighbors:
                    mac = entry.get("mac", "").lower()
                    ip = entry.get("ip", "")
                    arp_state = str(entry.get("state") or "").upper()
                    is_reachable = (ip in responded_ips) or (
                        arp_state in ("REACHABLE", "DELAY", "PROBE")
                    )
                    if not mac or not ip or not is_reachable:
                        continue
                    if local_nets and not _is_ip_in_networks(ip, local_nets):
                        continue
                    if mac in local_macs or ip in local_ips:
                        continue
                    existing_mac_peer = unmanaged_by_mac_pre.get(mac)
                    if existing_mac_peer is not None and existing_mac_peer.ip != ip:
                        ip_dup = ip_only_pre.pop(ip, None)
                        if ip_dup is not None and ip_dup.id != existing_mac_peer.id:
                            if ip_dup.alias and not existing_mac_peer.alias:
                                existing_mac_peer.alias = ip_dup.alias
                            if ip_dup.pinned and not existing_mac_peer.pinned:
                                existing_mac_peer.pinned = True
                            self._peers.pop(ip_dup.id, None)
                            self._session_identified.discard(ip_dup.id)
                        old_ip = existing_mac_peer.ip
                        existing_mac_peer.ip = ip
                        if existing_mac_peer.name == old_ip:
                            existing_mac_peer.name = ip
                        existing_mac_peer.alt_ips = [
                            a
                            for a in existing_mac_peer.alt_ips
                            if a != ip and (not local_nets or _is_ip_in_networks(a, local_nets))
                        ]
                        existing_mac_peer.web_url = ""
                        existing_mac_peer.ping_failures = 0
                        existing_mac_peer.last_seen = now
                        self._session_identified.discard(existing_mac_peer.id)
                        self._set_state(existing_mac_peer, "awake", now)
                        if existing_mac_peer.id not in migrated_ids:
                            migrated_ids.append(existing_mac_peer.id)
                        changed_existing = True
                        self._dirty_persist = True

                if self._prune_out_of_subnet_locked(local_nets) > 0:
                    changed_existing = True

                # Wake any existing offline peer that responded to our sweep ping
                for p in self._peers.values():
                    if p.ip in responded_ips and p.state == "offline":
                        p.ping_failures = 0
                        p.last_seen = now
                        self._set_state(p, "awake", now)
                        changed_existing = True

                # Prune or age out inaccessible unmanaged peers within swept subnets
                if sweep_subnet and swept_nets:
                    for pid, p in list(self._peers.items()):
                        if p.managed or p.is_self or p.pinned or not p.ip or p.ip in local_ips:
                            continue
                        if not _is_ip_in_networks(p.ip, swept_nets):
                            continue
                        if p.ip in responded_ips or p.ip in active_arp_ips:
                            p.ping_failures = 0
                            continue
                        if p.state == "offline" or p.ping_failures >= 2:
                            del self._peers[pid]
                            self._session_identified.discard(pid)
                            self._dirty_persist = True
                            changed_existing = True
                        else:
                            p.ping_failures += 1
                            if p.ping_failures >= 2:
                                self._set_state(p, "offline", now)
                                changed_existing = True

                known_macs: set[str] = set(local_macs)
                known_ips: set[str] = set(local_ips)
                unmanaged_by_mac: dict[str, PeerRecord] = {}
                ip_only_by_ip: dict[str, PeerRecord] = {}
                for p in self._peers.values():
                    if p.mac:
                        m_low = p.mac.lower()
                        known_macs.add(m_low)
                        if not p.managed:
                            unmanaged_by_mac[m_low] = p
                    for am in p.alt_macs:
                        known_macs.add(am.lower())
                    if p.ip:
                        known_ips.add(p.ip)
                        if not p.managed and not p.mac and p.id.startswith("ip-"):
                            ip_only_by_ip[p.ip] = p
                    for ai in p.alt_ips:
                        known_ips.add(ai)

                for entry in neighbors:
                    mac = entry.get("mac", "").lower()
                    ip = entry.get("ip", "")
                    arp_state = str(entry.get("state") or "").upper()
                    is_reachable = (ip in responded_ips) or (
                        arp_state in ("REACHABLE", "DELAY", "PROBE")
                    )
                    if not mac or not ip or not is_reachable:
                        continue
                    if local_nets and not _is_ip_in_networks(ip, local_nets):
                        continue
                    if mac in local_macs or ip in local_ips:
                        continue

                    # MAC IP-migration on existing unmanaged peer (before known_macs skip)
                    existing_mac_peer = unmanaged_by_mac.get(mac)
                    if existing_mac_peer is not None:
                        if existing_mac_peer.ip != ip:
                            ip_dup = ip_only_by_ip.pop(ip, None)
                            if ip_dup is not None and ip_dup.id != existing_mac_peer.id:
                                if ip_dup.alias and not existing_mac_peer.alias:
                                    existing_mac_peer.alias = ip_dup.alias
                                if ip_dup.pinned and not existing_mac_peer.pinned:
                                    existing_mac_peer.pinned = True
                                self._peers.pop(ip_dup.id, None)
                                self._session_identified.discard(ip_dup.id)
                            old_ip = existing_mac_peer.ip
                            existing_mac_peer.ip = ip
                            if existing_mac_peer.name == old_ip:
                                existing_mac_peer.name = ip
                            existing_mac_peer.alt_ips = [
                                a
                                for a in existing_mac_peer.alt_ips
                                if a != ip and (not local_nets or _is_ip_in_networks(a, local_nets))
                            ]
                            existing_mac_peer.web_url = ""
                            existing_mac_peer.ping_failures = 0
                            existing_mac_peer.last_seen = now
                            self._session_identified.discard(existing_mac_peer.id)
                            self._set_state(existing_mac_peer, "awake", now)
                            if existing_mac_peer.id not in migrated_ids:
                                migrated_ids.append(existing_mac_peer.id)
                            known_ips.add(ip)
                            changed_existing = True
                            self._dirty_persist = True
                        continue

                    # Upgrade ip-* peer when its MAC is now discovered
                    ip_peer = ip_only_by_ip.pop(ip, None)
                    if ip_peer is not None and mac not in known_macs:
                        new_pid = _peer_id_from_mac(mac)
                        if new_pid not in self._peers:
                            del self._peers[ip_peer.id]
                            ip_peer.id = new_pid
                            ip_peer.mac = mac
                            self._peers[new_pid] = ip_peer
                            unmanaged_by_mac[mac] = ip_peer
                        else:
                            ip_peer.mac = mac
                        known_macs.add(mac)
                        changed_existing = True
                        self._dirty_persist = True
                        continue

                    if mac in known_macs or ip in known_ips:
                        continue
                    pid = _peer_id_from_mac(mac)
                    if pid in self._peers:
                        self._peers[pid].ip = ip
                        continue
                    new_peer = PeerRecord(
                        id=pid,
                        name=ip,
                        ip=ip,
                        mac=mac,
                        managed=False,
                        paired=False,
                        state="awake",
                        prior_state="offline",
                        state_changed_at=now,
                        last_seen=now,
                    )
                    self._peers[pid] = new_peer
                    unmanaged_by_mac[mac] = new_peer
                    known_macs.add(mac)
                    known_ips.add(ip)
                    imported_ids.append(pid)

                # Also import any ping-responding IP missing from ARP cache (e.g. delayed/routed)
                for ip in sorted(responded_ips):
                    if ip in known_ips:
                        continue
                    if local_nets and not _is_ip_in_networks(ip, local_nets):
                        continue
                    pid = f"ip-{ip.replace('.', '-')}"
                    if pid in self._peers:
                        continue
                    self._peers[pid] = PeerRecord(
                        id=pid,
                        name=ip,
                        ip=ip,
                        mac="",
                        managed=False,
                        paired=False,
                        state="awake",
                        prior_state="offline",
                        state_changed_at=now,
                        last_seen=now,
                    )
                    known_ips.add(ip)
                    imported_ids.append(pid)

                to_identify: list[str] = list(imported_ids) + [
                    pid for pid in migrated_ids if pid not in imported_ids
                ]
                if sweep_subnet:
                    for p in self._peers.values():
                        if (
                            not p.managed
                            and not p.hidden
                            and p.state == "awake"
                            and p.ip
                            and p.id not in self._session_identified
                            and p.id not in to_identify
                        ):
                            to_identify.append(p.id)

            self._flush_transitions()
            if imported_ids or migrated_ids or changed_existing:
                self._emit_changed()
                self._persist_now()
            if to_identify:
                # Best-effort non-root identification for new/migrated/unrefreshed awake devices
                gw = get_default_gateway()
                fresh_set = set(imported_ids) | set(migrated_ids)
                with ThreadPoolExecutor(max_workers=min(3, len(to_identify))) as pool:
                    list(
                        pool.map(
                            lambda pid: self.identify_peer(
                                pid,
                                gateway_ip=gw,
                                preserve_existing_on_empty=(pid not in fresh_set),
                            ),
                            to_identify,
                        )
                    )
            return {
                "ok": True,
                "imported_arp": len(imported_ids),
                "migrated": len(migrated_ids),
                "responded_count": len(responded_ips),
                "broadcast_addrs": addrs,
            }
        finally:
            if sweep_subnet:
                self._sweep_lock.release()

    def _apply_identification(
        self,
        peer: PeerRecord,
        result: IdentificationResult,
        *,
        preserve_existing_on_empty: bool = False,
    ) -> bool:
        empty_transient = (
            preserve_existing_on_empty and (not result.open_ports) and bool(peer.open_ports)
        )
        peer.vendor = result.vendor or peer.vendor
        if result.device_type and (result.device_type != "Unknown Device" or not peer.device_type):
            peer.device_type = result.device_type
        if result.netbios_name:
            peer.netbios_name = result.netbios_name
        if result.mdns_name:
            peer.mdns_name = result.mdns_name
        if result.rdns_name:
            peer.rdns_name = result.rdns_name
        peer.randomized_mac = result.randomized_mac
        if (not peer.name or peer.name == peer.ip) and result.suggested_name:
            peer.name = result.suggested_name

        if empty_transient:
            return False

        peer.open_ports = list(result.open_ports)
        peer.http_title = result.http_title
        peer.http_server = result.http_server
        peer.ssh_banner = result.ssh_banner
        peer.web_url = result.web_url
        peer.identified_at = result.identified_at or self._clock()
        # Derive accurate service list strictly from open ports detected during identification
        svc_set: set[str] = set(peer.services) if peer.managed else set()
        if 22 in result.open_ports:
            svc_set.add("ssh")
            svc_set.add("sftp")
        if 445 in result.open_ports:
            svc_set.add("smb")
        if 3389 in result.open_ports:
            svc_set.add("rdp")
        if 5900 in result.open_ports:
            svc_set.add("vnc")
        if result.web_url:
            svc_set.add("web")
        peer.services = sorted(svc_set)
        return True

    def identify_peer(
        self,
        peer_id: str,
        identify_fn: Optional[Callable[..., IdentificationResult]] = None,
        gateway_ip: Optional[str] = None,
        preserve_existing_on_empty: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return {"ok": False, "error": "peer not found"}
            ip = peer.ip
            mac = peer.mac
        if not ip:
            return {"ok": False, "error": "peer has no IP address"}

        fn = identify_host if identify_fn is None else identify_fn
        result = fn(ip, mac, gateway_ip=gateway_ip)
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return {"ok": False, "error": "peer removed"}
            applied_ports = self._apply_identification(
                peer, result, preserve_existing_on_empty=preserve_existing_on_empty
            )
            if applied_ports:
                self._session_identified.add(peer_id)
            self._deduplicate_peers_locked()
            still = self._peers.get(peer_id)
            peer_dict = still.to_dict(now=self._clock()) if still is not None else None
        self._emit_changed()
        self._persist_now()
        return {"ok": True, "peer": peer_dict, "identification": result.to_dict()}

    def identify_unmanaged_peers(
        self,
        identify_fn: Optional[Callable[..., IdentificationResult]] = None,
    ) -> dict[str, Any]:
        with self._lock:
            targets = [
                p.id
                for p in self._peers.values()
                if not p.managed and not p.hidden and p.ip
            ]
        if not targets:
            return {"ok": True, "identified": 0}
        gw = get_default_gateway()
        fn = identify_host if identify_fn is None else identify_fn
        with ThreadPoolExecutor(max_workers=min(3, len(targets))) as pool:
            results = list(
                pool.map(lambda pid: self.identify_peer(pid, identify_fn=fn, gateway_ip=gw), targets)
            )
        count = sum(1 for r in results if r.get("ok"))
        return {"ok": True, "identified": count}

    def set_peer_hidden(self, peer_id: str, hidden: bool) -> bool:
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None or peer.is_self:
                return False
            peer.hidden = bool(hidden)
        self._emit_changed()
        self._persist_now()
        return True

    def set_peer_pinned(self, peer_id: str, pinned: bool) -> bool:
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return False
            peer.pinned = bool(pinned)
        self._emit_changed()
        self._persist_now()
        return True

    def add_manual_peer(
        self,
        name: str,
        ip: str,
        mac: str,
        alias: str = "",
        ssh_user: str = "",
        share_url: str = "",
        pinned: bool = False,
        muted: bool = False,
    ) -> dict[str, Any]:
        norm_mac = normalize_mac(mac) if mac.strip() else ""
        pid = _peer_id_from_mac(norm_mac) if norm_mac else f"manual-{name.lower().replace(' ', '-')}"
        now = self._clock()
        with self._lock:
            peer = PeerRecord(
                id=pid,
                name=name.strip() or ip.strip(),
                alias=alias.strip(),
                ip=ip.strip(),
                mac=norm_mac,
                managed=False,
                paired=False,
                state="offline",
                prior_state="offline",
                state_changed_at=now,
                ssh_user=ssh_user.strip(),
                share_url=share_url.strip(),
                pinned=bool(pinned),
                muted=bool(muted),
            )
            self._peers[pid] = peer
        self._emit_changed()
        self._persist_now()
        if ip.strip() and self._threads:
            def _identify_manual() -> None:
                try:
                    self._ping_fn(ip.strip())
                    if not norm_mac:
                        for entry in self._arp_fn():
                            if entry.get("ip") == ip.strip() and entry.get("mac"):
                                with self._lock:
                                    p_obj = self._peers.get(pid)
                                    if p_obj is not None and not p_obj.mac:
                                        p_obj.mac = entry["mac"].lower()
                                break
                    self.identify_peer(pid)
                except Exception:
                    pass
            threading.Thread(target=_identify_manual, daemon=True, name="lanpulse-manual-id").start()
        return peer.to_dict(now=now)

    def update_peer(self, peer_id: str, updates: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return None
            if "alias" in updates:
                peer.alias = str(updates["alias"]).strip()
            if "name" in updates and str(updates["name"]).strip():
                peer.name = str(updates["name"]).strip()
            if "ip" in updates:
                peer.ip = str(updates["ip"]).strip()
            if "mac" in updates and str(updates["mac"]).strip():
                peer.mac = normalize_mac(str(updates["mac"]))
            if "ssh_user" in updates:
                peer.ssh_user = str(updates["ssh_user"]).strip()
            if "share_url" in updates:
                peer.share_url = str(updates["share_url"]).strip()
            if "pinned" in updates:
                peer.pinned = bool(updates["pinned"])
            if "muted" in updates:
                peer.muted = bool(updates["muted"])
            if "hidden" in updates and not peer.is_self:
                peer.hidden = bool(updates["hidden"])
            result = peer.to_dict(now=self._clock())
        self._emit_changed()
        self._persist_now()
        return result

    def remove_peer(self, peer_id: str) -> bool:
        with self._lock:
            if peer_id == self.self_id:
                return False
            removed = self._peers.pop(peer_id, None) is not None
        if removed:
            self._emit_changed()
            self._persist_now()
        return removed

    def _udp_listener_loop(self) -> None:
        try:
            sock = _bind_udp_socket(self.config.udp_port)
        except OSError as exc:
            log.error("Failed to bind UDP listener on port %d: %s", self.config.udp_port, exc)
            return
        self._udp_sock = sock
        log.info("Monitor UDP listener active on port %d", self.config.udp_port)
        try:
            while not self._stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    msg = json.loads(data.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    self.handle_packet(msg, source_ip=addr[0])
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _tick_loop(self) -> None:
        # Send an initial discovery ping on startup
        try:
            self.trigger_discovery(sweep_subnet=False)
            if not self.client_mode:
                with self._lock:
                    needs_id = [
                        p.id
                        for p in self._peers.values()
                        if not p.managed and not p.hidden and p.ip and p.identified_at <= 0
                    ]
                if needs_id:
                    gw = get_default_gateway()
                    with ThreadPoolExecutor(max_workers=min(3, len(needs_id))) as pool:
                        list(pool.map(lambda pid: self.identify_peer(pid, gateway_ip=gw), needs_id))
                # Automatically sweep the local subnet in the background so devices
                # not yet in the ARP cache (e.g. NAS / printers) appear automatically.
                threading.Thread(
                    target=lambda: self.trigger_discovery(sweep_subnet=True),
                    daemon=True,
                    name="lanpulse-initial-sweep",
                ).start()
        except Exception:
            pass
        while not self._stop_event.wait(1.0):
            try:
                self.tick()
                if (
                    not self.client_mode
                    and self._last_subnet_sweep > 0
                    and (self._clock() - self._last_subnet_sweep) >= 300.0
                ):
                    threading.Thread(
                        target=lambda: self.trigger_discovery(sweep_subnet=True),
                        daemon=True,
                        name="lanpulse-periodic-sweep",
                    ).start()
            except Exception as exc:
                log.debug("monitor tick error: %s", exc)

    def start(self) -> None:
        if self._threads:
            return
        self._stop_event.clear()
        udp_t = threading.Thread(target=self._udp_listener_loop, daemon=True, name="mon-udp")
        tick_t = threading.Thread(target=self._tick_loop, daemon=True, name="mon-tick")
        udp_t.start()
        tick_t.start()
        self._threads = [udp_t, tick_t]

    def stop(self) -> None:
        self._stop_event.set()
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except OSError:
                pass
        if self._dirty_persist:
            self._persist_now()
        self._threads.clear()
