"""Localhost-only JSON control API (127.0.0.1:47556) for tray app & Plasma 6 widget."""

from __future__ import annotations

import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

from lanpulse import APP_NAME, LOCAL_API_PORT, VERSION
from lanpulse.launchers import launch_action
from lanpulse.monitor import LanPulseMonitor

log = logging.getLogger("lanpulse.local_api")


class _QuietHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class LocalAPIServer:
    """HTTP JSON API strictly bound to 127.0.0.1 for local desktop integrations."""

    def __init__(
        self,
        monitor: LanPulseMonitor,
        port: int = LOCAL_API_PORT,
        on_show_ui: Optional[Callable[[], None]] = None,
        get_update_info: Optional[Callable[[], Optional[dict[str, Any]]]] = None,
        on_check_update: Optional[Callable[[], None]] = None,
        on_prompt_update: Optional[Callable[[], None]] = None,
    ) -> None:
        self.monitor = monitor
        self.port = port
        self._on_show_ui = on_show_ui
        self._get_update_info = get_update_info
        self._on_check_update = on_check_update
        self._on_prompt_update = on_prompt_update
        self._server: Optional[_QuietHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def actual_port(self) -> int:
        if self._server is not None:
            return int(self._server.server_address[1])
        return self.port

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        monitor = self.monitor
        on_show_ui = self._on_show_ui
        get_update_info = self._get_update_info
        on_check_update = self._on_check_update
        on_prompt_update = self._on_prompt_update

        def _update_payload() -> Optional[dict[str, Any]]:
            if get_update_info is None:
                return None
            try:
                return get_update_info()
            except Exception:
                return None

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                log.debug("local_api: " + format, *args)

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0:
                    return {}
                raw = self.rfile.read(min(length, 65536)).decode("utf-8", errors="replace")
                try:
                    obj = json.loads(raw)
                    return obj if isinstance(obj, dict) else {}
                except json.JSONDecodeError:
                    return {}

            def do_OPTIONS(self) -> None:  # noqa: N802
                self._send_json(204, {})

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path.rstrip("/")
                if path == "/api/health":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "app": APP_NAME,
                            "version": VERSION,
                            "role": "client" if monitor.client_mode else "server",
                            "self_id": monitor.self_id,
                            "local": monitor.local_info,
                            "sleep_delay_sec": monitor.config.sleep_delay_sec,
                            "paired_secret_set": bool(monitor.effective_secret()),
                            "update_available": _update_payload(),
                        },
                    )
                    return
                if path == "/api/peers":
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    inc_self: Optional[bool] = None
                    if "include_self" in qs:
                        inc_self = qs["include_self"][0].lower() in ("1", "true", "yes")
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "version": VERSION,
                            "role": "client" if monitor.client_mode else "server",
                            "self_id": monitor.self_id,
                            "sleep_delay_sec": monitor.config.sleep_delay_sec,
                            "confirm_reboot": monitor.config.confirm_reboot,
                            "confirm_shutdown": monitor.config.confirm_shutdown,
                            "summary": monitor.get_summary(),
                            "peers": monitor.list_peers(include_self=inc_self),
                            "update_available": _update_payload(),
                        },
                    )
                    return
                self._send_json(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = urllib.parse.urlparse(self.path).path.rstrip("/")
                body = self._read_json_body()

                if path == "/api/discover":
                    sweep = bool(body.get("sweep", False))
                    if sweep:
                        threading.Thread(
                            target=lambda: monitor.trigger_discovery(sweep_subnet=True),
                            daemon=True,
                            name="lanpulse-api-sweep",
                        ).start()
                        self._send_json(200, {"ok": True, "scanning": True})
                        return
                    res = monitor.trigger_discovery(sweep_subnet=False)
                    self._send_json(200, res)
                    return

                if path == "/api/ui/show":
                    if on_show_ui is not None:
                        try:
                            on_show_ui()
                        except Exception as exc:
                            self._send_json(500, {"ok": False, "error": str(exc)})
                            return
                    self._send_json(200, {"ok": True})
                    return

                if path == "/api/update/check":
                    if on_check_update is not None:
                        try:
                            on_check_update()
                        except Exception as exc:
                            self._send_json(500, {"ok": False, "error": str(exc)})
                            return
                    self._send_json(200, {"ok": True})
                    return

                if path == "/api/update/prompt":
                    if on_prompt_update is not None:
                        try:
                            on_prompt_update()
                        except Exception as exc:
                            self._send_json(500, {"ok": False, "error": str(exc)})
                            return
                    self._send_json(200, {"ok": True})
                    return

                parts = [p for p in path.split("/") if p]
                # /api/peers/<id>/<action>
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "peers":
                    peer_id = urllib.parse.unquote(parts[2])
                    endpoint = parts[3]

                    if endpoint == "wake":
                        res = monitor.wake_peer(peer_id)
                        self._send_json(200 if res.get("ok") else 400, res)
                        return

                    if endpoint == "identify":
                        res = monitor.identify_peer(peer_id)
                        self._send_json(200 if res.get("ok") else 400, res)
                        return

                    if endpoint == "hide":
                        hidden = bool(body.get("hidden", True))
                        ok = monitor.set_peer_hidden(peer_id, hidden)
                        self._send_json(200 if ok else 404, {"ok": ok, "hidden": hidden})
                        return

                    if endpoint == "pin":
                        pinned = bool(body.get("pinned", True))
                        ok = monitor.set_peer_pinned(peer_id, pinned)
                        self._send_json(200 if ok else 404, {"ok": ok, "pinned": pinned})
                        return

                    if endpoint == "remove":
                        ok = monitor.remove_peer(peer_id)
                        self._send_json(200 if ok else 404, {"ok": ok})
                        return

                    if endpoint == "power":
                        action = str(body.get("action") or "").lower()
                        if action not in ("suspend", "reboot", "poweroff", "cancel_power"):
                            self._send_json(400, {"ok": False, "error": f"invalid action: {action}"})
                            return
                        if action == "suspend":
                            raw_delay = body.get("delay_sec")
                            delay_val = None if raw_delay is None else int(raw_delay)
                            res = monitor.sleep_peer(peer_id, delay_sec=delay_val)
                        elif action == "cancel_power":
                            res = monitor.cancel_peer_power(peer_id)
                        elif action == "reboot":
                            res = monitor.reboot_peer(peer_id)
                        else:
                            res = monitor.shutdown_peer(peer_id)
                        self._send_json(200 if res.get("ok") else 400, res)
                        return

                    if endpoint == "launch":
                        peer = monitor.get_peer(peer_id)
                        if peer is None:
                            self._send_json(404, {"ok": False, "error": "peer not found"})
                            return
                        action = str(body.get("action") or "").lower()
                        ok, msg = launch_action(action, peer, monitor.config)
                        self._send_json(200 if ok else 400, {"ok": ok, "message": msg})
                        return

                self._send_json(404, {"ok": False, "error": "not found"})

        return Handler

    def start(self) -> None:
        if self._server is not None:
            return
        self._server = _QuietHTTPServer(("127.0.0.1", self.port), self._make_handler())
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            daemon=True,
            name="lanpulse-local-api",
        )
        self._thread.start()
        log.info("Local control API listening on http://127.0.0.1:%d", self.actual_port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None
