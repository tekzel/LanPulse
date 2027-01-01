"""Headless system peer agent for LanPulse (UDP state broadcaster + HMAC power RPC)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Optional

from lanpulse import (
    AGENT_TCP_PORT,
    APP_NAME,
    DEFAULT_SECRET_FILE,
    HEARTBEAT_INTERVAL_SEC,
    PROTOCOL_VERSION,
    UDP_PORT,
    VERSION,
)
from lanpulse.config import read_secret_file
from lanpulse.netinfo import get_broadcast_addresses, get_local_host_info
from lanpulse.protocol import (
    NonceCache,
    broadcast_udp_json,
    sign_message,
    verify_message,
)
from lanpulse.updates import PendingUpdatesStatus, get_pending_updates_cached

log = logging.getLogger("lanpulse.agent")


class LogindBackend:
    """Minimal wrapper around org.freedesktop.login1 for suspend/reboot/poweroff."""

    def __init__(self, dry_run: bool = False) -> None:
        self.dry_run = dry_run
        self._bus = None
        self._mgr = None
        if not dry_run:
            self._connect()

    def _connect(self) -> None:
        import dbus  # type: ignore

        try:
            from dbus.mainloop.glib import DBusGMainLoop  # type: ignore

            DBusGMainLoop(set_as_default=True)
        except ImportError:
            pass

        self._bus = dbus.SystemBus()
        proxy = self._bus.get_object("org.freedesktop.login1", "/org/freedesktop/login1")
        self._mgr = dbus.Interface(proxy, "org.freedesktop.login1.Manager")

    def execute_power(self, action: str) -> None:
        if self.dry_run:
            log.info("[dry-run] Would execute logind power action: %s", action)
            return
        if self._mgr is None:
            self._connect()
        if action == "suspend":
            self._mgr.Suspend(False)
        elif action == "hibernate":
            self._mgr.Hibernate(False)
        elif action == "reboot":
            self._mgr.Reboot(False)
        elif action == "poweroff":
            self._mgr.PowerOff(False)
        else:
            raise ValueError(f"Unsupported power action: {action}")

    def detect_shutdown_state(self) -> str:
        """Return 'rebooting' if reboot.target job is active/waiting, else 'off'."""
        try:
            proc = subprocess.run(
                ["systemctl", "list-jobs", "--no-legend"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if proc.returncode == 0:
                text = proc.stdout.lower()
                if "reboot.target" in text or "kexec.target" in text:
                    return "rebooting"
        except (OSError, subprocess.SubprocessError):
            pass
        return "off"

    def detect_sleep_state(self) -> str:
        """Return 'hibernating' if hibernate.target job is active, else 'asleep'."""
        try:
            proc = subprocess.run(
                ["systemctl", "list-jobs", "--no-legend"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if proc.returncode == 0 and "hibernate.target" in proc.stdout.lower():
                return "hibernating"
        except (OSError, subprocess.SubprocessError):
            pass
        return "asleep"


def _bind_udp_listener(port: int) -> socket.socket:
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


class LanPulseAgent:
    """Broadcasts host state transitions and handles HMAC-authenticated power commands."""

    def __init__(
        self,
        secret_file: str = DEFAULT_SECRET_FILE,
        secret_override: Optional[str] = None,
        udp_port: int = UDP_PORT,
        tcp_port: int = AGENT_TCP_PORT,
        heartbeat_interval: float = HEARTBEAT_INTERVAL_SEC,
        bind_ip: str = "0.0.0.0",
        use_logind: bool = True,
        dry_run_power: bool = False,
        power_callback: Optional[Callable[[str], None]] = None,
        broadcast_addrs: Optional[list[str]] = None,
    ) -> None:
        self.secret_file = secret_file
        self._secret_override = secret_override
        self._secret_lock = threading.Lock()
        self._secret = (
            secret_override if secret_override is not None else read_secret_file(secret_file)
        )
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        self.heartbeat_interval = heartbeat_interval
        self.bind_ip = bind_ip
        self.use_logind = use_logind
        self.dry_run_power = dry_run_power
        self._power_callback = power_callback
        self._broadcast_addrs_override = broadcast_addrs

        self._stop_event = threading.Event()
        self._wakeup_event = threading.Event()
        self._reload_announce = threading.Event()
        self._nonce_cache = NonceCache()
        self._host_info = get_local_host_info(agent_port=tcp_port)
        self.peer_id = str(self._host_info["id"])

        self._power_lock = threading.Lock()
        self._pending_timer: Optional[threading.Timer] = None
        self._pending_action: Optional[str] = None
        self._pending_until: float = 0.0
        self._pending_requester: str = ""

        self._logind_backend: Optional[LogindBackend] = None
        if use_logind or not dry_run_power:
            if power_callback is None:
                try:
                    self._logind_backend = LogindBackend(dry_run=dry_run_power)
                except Exception as exc:
                    log.warning("Could not connect to logind backend: %s", exc)

        self._inhibitor_fd: Optional[int] = None
        self._glib_loop = None
        self._threads: list[threading.Thread] = []
        self._tcp_sock: Optional[socket.socket] = None
        self._udp_sock: Optional[socket.socket] = None
        self._actual_tcp_port = tcp_port

    @property
    def actual_tcp_port(self) -> int:
        return self._actual_tcp_port

    def reload_secret(self, announce: bool = True) -> str:
        with self._secret_lock:
            if self._secret_override is not None:
                return self._secret
            self._secret = read_secret_file(self.secret_file)
            secret = self._secret
            log.info(
                "Reloaded secret from %s (%s)",
                self.secret_file,
                "set" if self._secret else "empty",
            )
        if announce:
            self._reload_announce.set()
            self._wakeup_event.set()
        return secret

    def get_secret(self) -> str:
        with self._secret_lock:
            return self._secret

    def _build_envelope(
        self,
        msg_type: str,
        state: str = "awake",
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        info = get_local_host_info(agent_port=self._actual_tcp_port)
        self._host_info = info
        payload: dict[str, Any] = {
            "v": PROTOCOL_VERSION,
            "type": msg_type,
            "id": info["id"],
            "name": info["name"],
            "ip": info["ip"],
            "mac": info["mac"],
            "all_macs": info.get("all_macs", []),
            "all_ips": info.get("all_ips", []),
            "wol_enabled": info["wol_enabled"],
            "os": info["os"],
            "uptime_sec": info["uptime_sec"],
            "services": info["services"],
            "state": state,
            "agent_port": self._actual_tcp_port,
            "updates_available": int(info.get("updates_available") or 0),
            "updates_summary": str(info.get("updates_summary") or ""),
            "reboot_required": bool(info.get("reboot_required", False)),
        }
        if extra:
            payload.update(extra)
        return sign_message(payload, self.get_secret())

    def broadcast_state(
        self,
        msg_type: str,
        state: str,
        repeats: int = 1,
        delay_sec: float = 0.04,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        if self.udp_port <= 0:
            return
        env = self._build_envelope(msg_type=msg_type, state=state, extra=extra)
        addrs = (
            self._broadcast_addrs_override
            if self._broadcast_addrs_override is not None
            else get_broadcast_addresses()
        )
        broadcast_udp_json(env, self.udp_port, addrs, repeats=repeats, delay_sec=delay_sec)

    def _current_state_and_extra(self) -> tuple[str, dict[str, Any]]:
        with self._power_lock:
            if self._pending_action == "suspend" and self._pending_until > time.time():
                return "sleeping_soon", {
                    "countdown_until": self._pending_until,
                    "requester": self._pending_requester,
                }
        return "awake", {}

    def _schedule_power_action(
        self, action: str, delay_sec: int, requester: str = ""
    ) -> dict[str, Any]:
        now = time.time()
        with self._power_lock:
            if self._pending_timer is not None:
                self._pending_timer.cancel()
                self._pending_timer = None
            self._pending_action = action
            if action == "suspend" and delay_sec > 0:
                target_time = now + delay_sec
                self._pending_until = target_time
                self._pending_requester = requester
                timer = threading.Timer(delay_sec, self._execute_scheduled_power, args=(action,))
                timer.daemon = True
                self._pending_timer = timer
                timer.start()
                resp = {
                    "ok": True,
                    "action": action,
                    "state": "sleeping_soon",
                    "delay_sec": delay_sec,
                    "countdown_until": target_time,
                }
            else:
                self._pending_until = now + 0.15
                self._pending_requester = requester
                timer = threading.Timer(0.15, self._execute_scheduled_power, args=(action,))
                timer.daemon = True
                self._pending_timer = timer
                timer.start()
                resp = {
                    "ok": True,
                    "action": action,
                    "delay_sec": 0,
                }

        # Broadcast transition outside lock
        if action == "suspend" and delay_sec > 0:
            self.broadcast_state(
                "STATE_CHANGE",
                "sleeping_soon",
                repeats=3,
                extra={
                    "countdown_until": resp["countdown_until"],
                    "requester": requester,
                },
            )
        elif action == "suspend":
            self.broadcast_state("STATE_CHANGE", "asleep", repeats=3)
        elif action == "reboot":
            self.broadcast_state("STATE_CHANGE", "rebooting", repeats=3)
        elif action == "poweroff":
            self.broadcast_state("STATE_CHANGE", "off", repeats=3)
        return resp

    def cancel_pending_power(self) -> dict[str, Any]:
        with self._power_lock:
            was_pending = self._pending_timer is not None
            if self._pending_timer is not None:
                self._pending_timer.cancel()
                self._pending_timer = None
            self._pending_action = None
            self._pending_until = 0.0
            self._pending_requester = ""
        if was_pending:
            self.broadcast_state("HEARTBEAT", "awake", repeats=3)
        return {"ok": True, "cancelled": was_pending, "state": "awake"}

    def _execute_scheduled_power(self, action: str) -> None:
        with self._power_lock:
            self._pending_timer = None
            self._pending_action = None
            self._pending_until = 0.0
            self._pending_requester = ""

        if action == "suspend":
            self.broadcast_state("STATE_CHANGE", "asleep", repeats=3)
        elif action == "reboot":
            self.broadcast_state("STATE_CHANGE", "rebooting", repeats=3)
        elif action == "poweroff":
            self.broadcast_state("STATE_CHANGE", "off", repeats=3)

        if self._power_callback is not None:
            self._power_callback(action)
            return
        if self._logind_backend is not None:
            try:
                self._logind_backend.execute_power(action)
            except Exception as exc:
                log.error("Failed executing %s via logind: %s", action, exc)
        else:
            log.info("No logind backend configured; skipped %s", action)

    def handle_power_request(self, raw_line: str) -> dict[str, Any]:
        try:
            payload = json.loads(raw_line)
        except json.JSONDecodeError:
            return {"ok": False, "error": "invalid JSON"}

        secret = self.get_secret()
        if not secret:
            return {"ok": False, "error": "agent has no cluster secret configured"}

        ok, reason = verify_message(payload, secret, nonce_cache=self._nonce_cache)
        if not ok:
            log.warning("Rejected power command: %s", reason)
            return {"ok": False, "error": reason}

        target_id = str(payload.get("target_id") or "")
        if target_id and target_id != self.peer_id:
            return {"ok": False, "error": "target_id mismatch"}

        action = str(payload.get("action") or "").lower()
        if action == "status":
            state, extra = self._current_state_and_extra()
            return {
                "ok": True,
                "id": self.peer_id,
                "state": state,
                **extra,
            }
        if action == "cancel_power":
            return self.cancel_pending_power()
        if action == "suspend":
            try:
                delay_sec = max(0, min(300, int(payload.get("delay_sec", 0))))
            except (TypeError, ValueError):
                delay_sec = 0
            requester = str(payload.get("requester") or "")
            return self._schedule_power_action("suspend", delay_sec, requester=requester)
        if action in ("reboot", "poweroff"):
            requester = str(payload.get("requester") or "")
            return self._schedule_power_action(action, 0, requester=requester)
        return {"ok": False, "error": f"unknown action: {action}"}

    def _tcp_server_loop(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.bind_ip, self.tcp_port))
        sock.listen(16)
        sock.settimeout(0.5)
        self._tcp_sock = sock
        self._actual_tcp_port = int(sock.getsockname()[1])
        log.info("Power RPC listening on %s:%d", self.bind_ip, self._actual_tcp_port)

        try:
            while not self._stop_event.is_set():
                try:
                    conn, addr = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                t = threading.Thread(
                    target=self._handle_tcp_client, args=(conn, addr), daemon=True
                )
                t.start()
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _handle_tcp_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        try:
            conn.settimeout(3.0)
            buf = b""
            while len(buf) < 16384:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    break
            line = buf.decode("utf-8", errors="replace").splitlines()[0].strip() if buf else ""
            resp = self.handle_power_request(line)
            conn.sendall((json.dumps(resp, separators=(",", ":")) + "\n").encode("utf-8"))
        except OSError as exc:
            log.debug("TCP client %s error: %s", addr, exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _udp_discover_loop(self) -> None:
        if self.udp_port <= 0:
            return
        try:
            sock = _bind_udp_listener(self.udp_port)
        except OSError as exc:
            log.warning("Could not bind UDP %d for DISCOVER responses: %s", self.udp_port, exc)
            return
        self._udp_sock = sock
        try:
            while not self._stop_event.is_set():
                try:
                    data, _ = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    msg = json.loads(data.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "DISCOVER":
                    state, extra = self._current_state_and_extra()
                    self.broadcast_state("HEARTBEAT", state, repeats=1, extra=extra)
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def _heartbeat_loop(self) -> None:
        if self.udp_port <= 0:
            return

        def _on_updates_checked(status: PendingUpdatesStatus) -> None:
            if not self._stop_event.is_set() and (
                status.updates_available > 0 or status.reboot_required
            ):
                st, ex = self._current_state_and_extra()
                self.broadcast_state("HEARTBEAT", st, repeats=1, extra=ex)

        # Trigger initial non-blocking package check so updates show shortly after boot
        get_pending_updates_cached(trigger_refresh=True, on_updated=_on_updates_checked)
        # Initial announcement immediately
        state, extra = self._current_state_and_extra()
        self.broadcast_state("HEARTBEAT", state, repeats=1, extra=extra)
        while not self._stop_event.is_set():
            self._wakeup_event.wait(self.heartbeat_interval)
            self._wakeup_event.clear()
            if self._stop_event.is_set():
                break
            repeats = 2 if self._reload_announce.is_set() else 1
            self._reload_announce.clear()
            state, extra = self._current_state_and_extra()
            self.broadcast_state(
                "HEARTBEAT",
                state,
                repeats=repeats,
                delay_sec=0.05 if repeats > 1 else 0.04,
                extra=extra,
            )

    def _acquire_inhibitor(self, mgr: Any) -> None:
        self._release_inhibitor()
        try:
            fd_obj = mgr.Inhibit(
                "sleep:shutdown",
                "LanPulse Agent",
                "Broadcast sleep/shutdown state to LAN peers",
                "delay",
            )
            self._inhibitor_fd = fd_obj.take()
            log.debug("Acquired logind delay inhibitor fd=%d", self._inhibitor_fd)
        except Exception as exc:
            log.warning("Failed to acquire logind delay inhibitor: %s", exc)

    def _release_inhibitor(self) -> None:
        if self._inhibitor_fd is not None:
            try:
                os.close(self._inhibitor_fd)
            except OSError:
                pass
            self._inhibitor_fd = None

    def _run_logind_loop(self) -> None:
        try:
            import dbus  # type: ignore
            from dbus.mainloop.glib import DBusGMainLoop  # type: ignore
            from gi.repository import GLib  # type: ignore
        except ImportError as exc:
            log.warning("dbus/GLib unavailable (%s); logind hooks disabled", exc)
            return

        mainloop = DBusGMainLoop(set_as_default=True)
        bus = dbus.SystemBus(private=True, mainloop=mainloop)
        proxy = bus.get_object("org.freedesktop.login1", "/org/freedesktop/login1")
        mgr = dbus.Interface(proxy, "org.freedesktop.login1.Manager")
        self._acquire_inhibitor(mgr)

        def on_prepare_for_sleep(active: bool) -> None:
            if active:
                state = (
                    self._logind_backend.detect_sleep_state()
                    if self._logind_backend
                    else "asleep"
                )
                log.info("PrepareForSleep(True) -> broadcasting %s", state)
                self.broadcast_state("STATE_CHANGE", state, repeats=3, delay_sec=0.04)
                self._release_inhibitor()
            else:
                log.info("PrepareForSleep(False) -> resumed, re-acquiring inhibitor")
                self._acquire_inhibitor(mgr)
                def announce_wake() -> None:
                    time.sleep(1.5)
                    self.broadcast_state("HEARTBEAT", "awake", repeats=2, delay_sec=0.1)
                threading.Thread(target=announce_wake, daemon=True).start()

        def on_prepare_for_shutdown(active: bool) -> None:
            if active:
                state = (
                    self._logind_backend.detect_shutdown_state()
                    if self._logind_backend
                    else "off"
                )
                log.info("PrepareForShutdown(True) -> broadcasting %s", state)
                self.broadcast_state("STATE_CHANGE", state, repeats=3, delay_sec=0.04)
                self._release_inhibitor()
            else:
                self._acquire_inhibitor(mgr)

        bus.add_signal_receiver(
            on_prepare_for_sleep,
            signal_name="PrepareForSleep",
            dbus_interface="org.freedesktop.login1.Manager",
            path="/org/freedesktop/login1",
        )
        bus.add_signal_receiver(
            on_prepare_for_shutdown,
            signal_name="PrepareForShutdown",
            dbus_interface="org.freedesktop.login1.Manager",
            path="/org/freedesktop/login1",
        )

        self._glib_loop = GLib.MainLoop()
        log.info("Subscribed to systemd-logind PrepareForSleep / PrepareForShutdown")
        try:
            self._glib_loop.run()
        finally:
            self._release_inhibitor()
            try:
                bus.close()
            except Exception:
                pass

    def start_background(self) -> None:
        self._stop_event.clear()
        self._wakeup_event.clear()
        self._reload_announce.clear()
        tcp_t = threading.Thread(target=self._tcp_server_loop, daemon=True, name="agent-tcp")
        udp_t = threading.Thread(target=self._udp_discover_loop, daemon=True, name="agent-udp")
        hb_t = threading.Thread(target=self._heartbeat_loop, daemon=True, name="agent-hb")
        tcp_t.start()
        udp_t.start()
        hb_t.start()
        self._threads = [tcp_t, udp_t, hb_t]

        # Wait briefly until TCP port is bound (useful when tcp_port=0 in tests)
        deadline = time.time() + 2.0
        while self._tcp_sock is None and time.time() < deadline:
            time.sleep(0.01)

    def run_forever(self) -> None:
        self.start_background()
        if self.use_logind:
            self._run_logind_loop()
        else:
            while not self._stop_event.is_set():
                time.sleep(0.5)

    def stop(self) -> None:
        self._stop_event.set()
        self._wakeup_event.set()
        with self._power_lock:
            if self._pending_timer is not None:
                self._pending_timer.cancel()
                self._pending_timer = None
        if self._glib_loop is not None:
            try:
                self._glib_loop.quit()
            except Exception:
                pass
        for sock in (self._tcp_sock, self._udp_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self._release_inhibitor()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LanPulse headless peer agent")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument("--secret-file", default=DEFAULT_SECRET_FILE)
    parser.add_argument("--udp-port", type=int, default=UDP_PORT)
    parser.add_argument("--tcp-port", type=int, default=AGENT_TCP_PORT)
    parser.add_argument("--heartbeat-interval", type=float, default=HEARTBEAT_INTERVAL_SEC)
    parser.add_argument("--no-logind", action="store_true", help="Disable systemd-logind D-Bus hooks")
    parser.add_argument("--dry-run-power", action="store_true", help="Log power commands without executing")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    agent = LanPulseAgent(
        secret_file=args.secret_file,
        udp_port=args.udp_port,
        tcp_port=args.tcp_port,
        heartbeat_interval=args.heartbeat_interval,
        use_logind=not args.no_logind,
        dry_run_power=args.dry_run_power,
    )

    def handle_sigterm(_signum: int, _frame: Any) -> None:
        log.info("Shutting down LanPulse agent")
        agent.stop()

    def handle_sighup(_signum: int, _frame: Any) -> None:
        agent.reload_secret()

    signal.signal(signal.SIGTERM, handle_sigterm)
    signal.signal(signal.SIGINT, handle_sigterm)
    signal.signal(signal.SIGHUP, handle_sighup)

    try:
        agent.run_forever()
    except KeyboardInterrupt:
        agent.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
