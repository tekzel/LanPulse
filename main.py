#!/usr/bin/env python3
"""LanPulse entrypoint — Qt System Tray App, Dashboard, and Localhost Control API."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import urllib.request
from pathlib import Path

from lanpulse import APP_ID, APP_NAME, LOCAL_API_PORT
from lanpulse.config import AppConfig
from lanpulse.local_api import LocalAPIServer
from lanpulse.monitor import LanPulseMonitor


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LanPulse network monitor & Wake-on-LAN")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to system tray")
    parser.add_argument("--headless", action="store_true", help="Run monitor + local API without Qt GUI")
    parser.add_argument("--api-port", type=int, default=0, help="Override localhost API port")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    cfg = AppConfig.load()
    api_port = args.api_port if args.api_port > 0 else (cfg.local_api_port or LOCAL_API_PORT)

    if not args.headless and _try_focus_existing(api_port):
        return 0

    monitor = LanPulseMonitor(cfg, start_network=True)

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
    from lanpulse.ui.main_window import MainWindow

    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    if hasattr(app, "setDesktopFileName"):
        app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)

    repo_dir = Path(__file__).resolve().parent
    window = MainWindow(monitor, repo_dir=repo_dir, enable_tray=True)

    api = LocalAPIServer(
        monitor,
        port=api_port,
        on_show_ui=lambda: window.bridge.show_ui_requested.emit(),
    )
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
