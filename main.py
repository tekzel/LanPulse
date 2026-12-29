#!/usr/bin/env python3
"""LanPulse entrypoint — Qt System Tray App, Dashboard, and Localhost Control API."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import urllib.request
from pathlib import Path

from lanpulse import APP_ID, APP_NAME, LOCAL_API_PORT, VERSION
from lanpulse.config import AppConfig
from lanpulse.local_api import LocalAPIServer
from lanpulse.monitor import LanPulseMonitor
from lanpulse.updater import apply_self_update, check_for_update_detailed


def _try_focus_existing(port: int) -> bool:
    """If an instance is already running, ask it to show its dashboard and return True."""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ui/show",
            method="POST",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=0.6) as resp:
            return resp.status == 200
    except Exception:
        return False


def _run_cli_update_check() -> int:
    res = check_for_update_detailed(timeout=5.0)
    print(res.message)
    if res.status == "update_available" and res.info is not None:
        if sys.stdin.isatty():
            answer = input("Update LanPulse now? [y/N]: ").strip().lower()
            if answer in ("y", "yes"):
                ok, msg, restart_agent = apply_self_update(log_cb=print)
                if ok:
                    print(f"[OK] {msg}")
                    if restart_agent:
                        print(
                            "Note: Restart the local agent service to pick up changes:\n"
                            "  sudo systemctl restart lanpulse-agent.service"
                        )
                    return 0
                print(f"[ERROR] Update failed: {msg}", file=sys.stderr)
                return 1
        return 0
    return 0 if res.status in ("up_to_date", "disabled") else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LanPulse network monitor & Wake-on-LAN")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    parser.add_argument(
        "--role",
        choices=("server", "client"),
        default="",
        help="Override configured role ('server' full controller or 'client' minimal companion)",
    )
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument("--headless", action="store_true", help="Run monitor + local API without Qt GUI")
    parser.add_argument("--api-port", type=int, default=0, help="Override localhost API port")
    parser.add_argument(
        "--check-update",
        action="store_true",
        help="Check GitHub for a newer LanPulse version and exit",
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="Skip checking GitHub for a newer LanPulse version on startup",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    if args.check_update:
        return _run_cli_update_check()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    cfg = AppConfig.load()
    if args.role:
        cfg.role = args.role
    effective_role = cfg.role if cfg.role in ("server", "client") else "server"
    api_port = args.api_port if args.api_port > 0 else (cfg.local_api_port or LOCAL_API_PORT)

    if not args.headless and _try_focus_existing(api_port):
        return 0

    monitor = LanPulseMonitor(
        cfg,
        start_network=True,
        client_mode=(effective_role == "client"),
    )

    if args.headless:
        api = LocalAPIServer(monitor, port=api_port)
        api.start()

        def _stop(_sig, _frame):
            api.stop()
            monitor.stop()
            sys.exit(0)

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
        signal.pause()
        return 0

    from lanpulse.qt_compat import QtWidgets, exec_app

    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)

    repo_dir = Path(__file__).resolve().parent
    if effective_role == "client":
        from lanpulse.ui.client_window import ClientWindow

        window = ClientWindow(
            monitor,
            repo_dir=repo_dir,
            enable_tray=True,
            skip_update_check=args.no_update_check,
        )
    else:
        from lanpulse.ui.main_window import MainWindow

        window = MainWindow(
            monitor,
            repo_dir=repo_dir,
            enable_tray=True,
            skip_update_check=args.no_update_check,
        )

    api = LocalAPIServer(
        monitor,
        port=api_port,
        on_show_ui=lambda: window.bridge.show_ui_requested.emit(),
        get_update_info=window.current_update_dict,
        on_check_update=lambda: window.bridge.check_update_requested.emit(),
        on_prompt_update=lambda: window.bridge.prompt_update_requested.emit(),
    )
    window.set_before_restart_callback(lambda: (api.stop(), monitor.stop()))
    api.start()

    if not args.minimized or window.tray is None:
        window.show()

    try:
        return int(exec_app(app))
    finally:
        api.stop()
        monitor.stop()


if __name__ == "__main__":
    sys.exit(main())
