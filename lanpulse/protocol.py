"""Wire protocol: HMAC-SHA256 signing, replay protection, WoL, and TCP power RPC."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time
from typing import Any, Iterable, Optional

from lanpulse import (
    AGENT_TCP_PORT,
    NONCE_TTL_SEC,
    PROTOCOL_VERSION,
    TIMESTAMP_SKEW_SEC,
    WOL_PORT,
)

_MAC_HEX_RE = re.compile(r"^[0-9a-fA-F]{12}$")


def canonical_json(payload: dict[str, Any]) -> bytes:
    """Serialize a dict deterministically without the 'sig' field."""
    filtered = {k: v for k, v in payload.items() if k != "sig"}
    return json.dumps(filtered, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sign_message(payload: dict[str, Any], secret: str) -> dict[str, Any]:
    """Return a copy of payload with protocol metadata and HMAC-SHA256 signature."""
    msg = dict(payload)
    msg.setdefault("v", PROTOCOL_VERSION)
    msg.setdefault("ts", int(time.time()))
    msg.setdefault("nonce", secrets.token_hex(8))
    if secret:
        digest = hmac.new(
            secret.encode("utf-8"),
            canonical_json(msg),
            hashlib.sha256,
        ).hexdigest()
        msg["sig"] = digest
    return msg


def verify_signature(payload: dict[str, Any], secret: str) -> bool:
    """Verify HMAC-SHA256 signature using constant-time comparison."""
    if not secret:
        return False
    sig = payload.get("sig")
    if not isinstance(sig, str) or not sig:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        canonical_json(payload),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected)


class NonceCache:
    """Thread-safe replay-protection cache with TTL."""

    def __init__(self, ttl: float = NONCE_TTL_SEC) -> None:
        self._ttl = ttl
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def check_and_add(self, nonce: str, now: Optional[float] = None) -> bool:
        """Return True if nonce is fresh and record it; False if already seen."""
        if not isinstance(nonce, str) or len(nonce) < 8:
            return False
        current = time.time() if now is None else now
        with self._lock:
            self._prune(current)
            if nonce in self._seen:
                return False
            self._seen[nonce] = current
            return True

    def _prune(self, current: float) -> None:
        cutoff = current - self._ttl
        expired = [k for k, ts in self._seen.items() if ts < cutoff]
        for k in expired:
            del self._seen[k]


def verify_message(
    payload: dict[str, Any],
    secret: str,
    nonce_cache: Optional[NonceCache] = None,
    max_skew: float = TIMESTAMP_SKEW_SEC,
    now: Optional[float] = None,
) -> tuple[bool, str]:
    """Validate version, HMAC signature, timestamp skew, and optional nonce uniqueness."""
    if not isinstance(payload, dict):
        return False, "invalid payload"
    if payload.get("v") != PROTOCOL_VERSION:
        return False, "unsupported protocol version"
    if not verify_signature(payload, secret):
        return False, "invalid signature"
    ts = payload.get("ts")
    if not isinstance(ts, (int, float)):
        return False, "missing timestamp"
    current = time.time() if now is None else now
    if abs(current - float(ts)) > max_skew:
        return False, "timestamp expired"
    if nonce_cache is not None:
        nonce = payload.get("nonce", "")
        if not nonce_cache.check_and_add(str(nonce), now=current):
            return False, "replayed nonce"
    return True, "ok"


def normalize_mac(mac: str) -> str:
    """Normalize a MAC address to lowercase colon-separated format."""
    cleaned = re.sub(r"[^0-9a-fA-F]", "", mac or "")
    if not _MAC_HEX_RE.match(cleaned):
        raise ValueError(f"Invalid MAC address: {mac!r}")
    return ":".join(cleaned[i : i + 2].lower() for i in range(0, 12, 2))


def build_magic_packet(mac: str) -> bytes:
    """Build a standard 102-byte Wake-on-LAN magic packet."""
    normalized = normalize_mac(mac)
    mac_bytes = bytes.fromhex(normalized.replace(":", ""))
    return (b"\xff" * 6) + (mac_bytes * 16)


def send_wol(
    mac: str,
    broadcast_addrs: Optional[Iterable[str]] = None,
    port: int = WOL_PORT,
    repeats: int = 3,
    delay_sec: float = 0.05,
) -> int:
    """Send WoL magic packets to one or more broadcast addresses. Returns packets sent."""
    packet = build_magic_packet(mac)
    targets: list[str] = []
    if broadcast_addrs:
        for addr in broadcast_addrs:
            if addr and addr not in targets:
                targets.append(addr)
    if "255.255.255.255" not in targets:
        targets.append("255.255.255.255")

    sent = 0
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for i in range(max(1, repeats)):
            for target in targets:
                try:
                    sock.sendto(packet, (target, port))
                    sent += 1
                except OSError:
                    continue
            if i + 1 < repeats and delay_sec > 0:
                time.sleep(delay_sec)
    finally:
        sock.close()
    return sent


def send_power_command(
    ip: str,
    port: int = AGENT_TCP_PORT,
    target_id: str = "",
    action: str = "suspend",
    secret: str = "",
    delay_sec: int = 0,
    requester: str = "",
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Send an HMAC-signed TCP power RPC command to a LanPulse agent."""
    if not ip:
        return {"ok": False, "error": "missing peer IP"}
    if not secret:
        return {"ok": False, "error": "no cluster secret configured"}

    req: dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "action": action,
        "target_id": target_id,
        "delay_sec": int(max(0, min(300, delay_sec))),
        "requester": requester,
    }
    signed = sign_message(req, secret)
    wire = (json.dumps(signed, separators=(",", ":")) + "\n").encode("utf-8")

    try:
        with socket.create_connection((ip, int(port)), timeout=timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(wire)
            chunks: list[bytes] = []
            while True:
                data = conn.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\n" in data:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return {"ok": False, "error": "empty response from agent"}
        return json.loads(raw.splitlines()[0])
    except OSError as exc:
        return {"ok": False, "error": f"connection failed: {exc}"}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid JSON response: {exc}"}


def broadcast_udp_json(
    payload: dict[str, Any],
    udp_port: int,
    broadcast_addrs: Optional[Iterable[str]] = None,
    repeats: int = 1,
    delay_sec: float = 0.04,
) -> int:
    """Broadcast a JSON envelope over UDP to all specified broadcast addresses."""
    targets: list[str] = []
    if broadcast_addrs:
        for addr in broadcast_addrs:
            if addr and addr not in targets:
                targets.append(addr)
    if "255.255.255.255" not in targets:
        targets.append("255.255.255.255")

    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sent = 0
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for i in range(max(1, repeats)):
            for target in targets:
                try:
                    sock.sendto(data, (target, udp_port))
                    sent += 1
                except OSError:
                    continue
            if i + 1 < repeats and delay_sec > 0:
                time.sleep(delay_sec)
    finally:
        sock.close()
    return sent
