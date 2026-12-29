"""Minimal Client Companion window for LanPulse client PCs (e.g. Ruby)."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from lanpulse import APP_NAME, STATE_LABELS, VERSION
from lanpulse.monitor import LanPulseMonitor, PeerRecord
from lanpulse.qt_compat import QtCore, QtWidgets, Signal, exec_dialog
from lanpulse.ui.peer_card import STATE_COLORS
from lanpulse.ui.settings_dialog import SettingsDialog
from lanpulse.ui.tray import LanPulseTray, build_tray_icon
from lanpulse.ui.update_dialog import UpdateDialog
from lanpulse.updater import UpdateCheckResult, UpdateInfo, check_for_update_detailed


def _is_agent_service_active() -> Optional[bool]:
    if not shutil.which("systemctl"):
        return None
    try:
        res = subprocess.run(
            ["systemctl", "is-active", "--quiet", "lanpulse-agent.service"],
            timeout=2,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None


class ClientBridge(QtCore.QObject):
    """Marshals background monitor/API callbacks onto the Qt GUI thread."""

    peers_changed = Signal()
    state_transition = Signal(object, str, str)
    show_ui_requested = Signal()
    status_message = Signal(str)
    update_check_done = Signal(object, bool)
    check_update_requested = Signal()
    prompt_update_requested = Signal()


class ClientWindow(QtWidgets.QMainWindow):
    """Compact status-only companion showing this PC, Pairing, WoL, and Cancel Sleep."""

    def __init__(
        self,
        monitor: LanPulseMonitor,
        repo_dir: Path | None = None,
        enable_tray: bool = True,
        skip_update_check: bool = False,
    ) -> None:
        super().__init__()
        self.monitor = monitor
        self.repo_dir = repo_dir or Path(__file__).resolve().parent.parent
        self._quitting = False
        self._pending_update: Optional[UpdateInfo] = None
        self._update_check_running = False
        self._before_restart_cb: Optional[Callable[[], None]] = None

        self.setWindowTitle(f"{APP_NAME} Client v{VERSION}")
        self.setWindowIcon(build_tray_icon())
        self.setMinimumSize(440, 320)
        self.resize(460, 350)

        self.bridge = ClientBridge(self)
        self.bridge.peers_changed.connect(self.refresh_status)
        self.bridge.state_transition.connect(self._on_state_transition)
        self.bridge.show_ui_requested.connect(self.raise_dashboard)
        self.bridge.status_message.connect(lambda msg: self.status_bar.showMessage(msg))
        self.bridge.update_check_done.connect(self._on_update_check_done)
        self.bridge.check_update_requested.connect(lambda: self.check_for_updates(manual=True))
        self.bridge.prompt_update_requested.connect(self.open_update_dialog)

        self.monitor.add_peers_changed_listener(lambda: self.bridge.peers_changed.emit())
        self.monitor.add_state_transition_listener(
            lambda peer, old_s, new_s: self.bridge.state_transition.emit(peer, old_s, new_s)
        )

        self._build_ui()

        self.tray: LanPulseTray | None = None
        if enable_tray and QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = LanPulseTray(self.monitor, self, role="client")
            self.tray.show_dashboard_requested.connect(self.raise_dashboard)
            self.tray.open_settings_requested.connect(self.open_settings)
            self.tray.check_updates_requested.connect(lambda: self.check_for_updates(manual=True))
            self.tray.prompt_update_requested.connect(self.open_update_dialog)
            self.tray.cancel_requested.connect(self._on_cancel_sleep)
            self.tray.quit_requested.connect(self.quit_app)
            self.tray.show()

        self._countdown_timer = QtCore.QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self.refresh_status)
        self._countdown_timer.start()

        self._update_timer = QtCore.QTimer(self)
        self._update_timer.setInterval(
            int(self.monitor.config.update_check_interval_hours) * 3600 * 1000
        )
        self._update_timer.timeout.connect(self._periodic_update_check)
        if self.monitor.config.check_updates_enabled and not skip_update_check:
            self._update_timer.start()
            QtCore.QTimer.singleShot(1500, lambda: self.check_for_updates(manual=False))

        self.refresh_status()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QMainWindow, QWidget#Root { background-color: #0f172a; color: #f8fafc; }"
            "QFrame#StatusCard { background-color: #1e293b; border: 1px solid #334155; border-radius: 10px; }"
            "QFrame#SleepBanner { background-color: #451a03; border: 1px solid #f59e0b; border-radius: 10px; }"
            "QPushButton { background-color: #1e293b; color: #e2e8f0; border: 1px solid #334155;"
            "border-radius: 6px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #334155; }"
            "QStatusBar { background-color: #0b1120; color: #94a3b8; border-top: 1px solid #1e293b; }"
        )

        central = QtWidgets.QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(12)

        # Header
        header = QtWidgets.QHBoxLayout()
        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(1)
        title = QtWidgets.QLabel(f"{APP_NAME} Client")
        tf = title.font()
        tf.setPointSize(14)
        tf.setBold(True)
        title.setFont(tf)
        subtitle = QtWidgets.QLabel(f"v{VERSION} · Client companion mode")
        subtitle.setStyleSheet("color: #94a3b8; font-size: 9pt;")
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col, 1)

        self.update_btn = QtWidgets.QPushButton("Update available")
        self.update_btn.setVisible(False)
        self.update_btn.setStyleSheet(
            "QPushButton { background-color: #2563eb; color: #ffffff; font-weight: bold;"
            "border: 1px solid #3b82f6; border-radius: 6px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #3b82f6; }"
        )
        self.update_btn.clicked.connect(self.open_update_dialog)
        header.addWidget(self.update_btn)

        settings_btn = QtWidgets.QPushButton("Settings")
        settings_btn.clicked.connect(self.open_settings)
        header.addWidget(settings_btn)
        layout.addLayout(header)

        # Sleep countdown banner (only shown during sleeping_soon)
        self.sleep_banner = QtWidgets.QFrame()
        self.sleep_banner.setObjectName("SleepBanner")
        self.sleep_banner.setVisible(False)
        banner_layout = QtWidgets.QHBoxLayout(self.sleep_banner)
        banner_layout.setContentsMargins(12, 10, 12, 10)
        self.sleep_banner_label = QtWidgets.QLabel()
        self.sleep_banner_label.setWordWrap(True)
        self.sleep_banner_label.setStyleSheet("color: #fde68a; font-weight: bold;")
        banner_layout.addWidget(self.sleep_banner_label, 1)
        self.cancel_sleep_btn = QtWidgets.QPushButton("Cancel Sleep")
        self.cancel_sleep_btn.setStyleSheet(
            "QPushButton { background-color: #f59e0b; color: #0f172a; font-weight: bold;"
            "border-radius: 6px; padding: 6px 14px; border: none; }"
            "QPushButton:hover { background-color: #fbbf24; }"
        )
        self.cancel_sleep_btn.clicked.connect(lambda: self._on_cancel_sleep(self.monitor.self_id))
        banner_layout.addWidget(self.cancel_sleep_btn)
        layout.addWidget(self.sleep_banner)

        # This PC card
        card = QtWidgets.QFrame()
        card.setObjectName("StatusCard")
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        self.dot_label = QtWidgets.QLabel("●")
        df = self.dot_label.font()
        df.setPointSize(12)
        self.dot_label.setFont(df)
        top.addWidget(self.dot_label)

        self.host_label = QtWidgets.QLabel()
        hf = self.host_label.font()
        hf.setPointSize(12)
        hf.setBold(True)
        self.host_label.setFont(hf)
        top.addWidget(self.host_label, 1)

        self.state_pill = QtWidgets.QLabel()
        pf = self.state_pill.font()
        pf.setPointSize(8)
        pf.setBold(True)
        self.state_pill.setFont(pf)
        top.addWidget(self.state_pill)
        card_layout.addLayout(top)

        form = QtWidgets.QFormLayout()
        form.setSpacing(6)
        self.ip_val = QtWidgets.QLabel()
        self.mac_val = QtWidgets.QLabel()
        self.os_val = QtWidgets.QLabel()
        self.agent_val = QtWidgets.QLabel()
        self.paired_val = QtWidgets.QLabel()
        self.wol_val = QtWidgets.QLabel()

        for lbl, val in (
            ("IP address:", self.ip_val),
            ("Ethernet MAC:", self.mac_val),
            ("OS:", self.os_val),
            ("System agent:", self.agent_val),
            ("Pairing:", self.paired_val),
            ("Wake-on-LAN:", self.wol_val),
        ):
            k = QtWidgets.QLabel(lbl)
            k.setStyleSheet("color: #94a3b8;")
            form.addRow(k, val)
        card_layout.addLayout(form)
        layout.addWidget(card)

        note = QtWidgets.QLabel(
            "This PC is in Client mode — it reports its power state to your LanPulse server "
            "and alerts you before remote sleep so you can cancel if needed."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748b; font-size: 8.5pt;")
        layout.addWidget(note)
        layout.addStretch(1)

        self.status_bar = self.statusBar()
        self.status_bar.showMessage(f"{APP_NAME} Client v{VERSION} ready")

    def refresh_status(self) -> None:
        me = self.monitor.get_peer(self.monitor.self_id) or {}
        state = str(me.get("state") or "awake")
        color = STATE_COLORS.get(state, "#22c55e")
        name = str(me.get("display_name") or self.monitor.local_info.get("name") or "this PC")

        self.host_label.setText(name)
        self.dot_label.setStyleSheet(f"color: {color};")
        pill_text = STATE_LABELS.get(state, state.title())
        rem = 0
        if state == "sleeping_soon":
            rem = max(0, int(round(float(me.get("countdown_until") or 0) - time.time())))
            pill_text = f"Sleeping in {rem}s"
            req = str(me.get("requester") or "server")
            self.sleep_banner_label.setText(
                f"Remote sleep requested by {req} — suspending in {rem}s."
            )
            self.sleep_banner.setVisible(True)
        else:
            self.sleep_banner.setVisible(False)

        self.state_pill.setText(f"  {pill_text}  ")
        self.state_pill.setStyleSheet(
            f"background-color: {color}26; color: {color}; border: 1px solid {color}66;"
            "border-radius: 9px; padding: 2px 8px;"
        )

        self.ip_val.setText(str(me.get("ip") or self.monitor.local_info.get("ip") or "—"))
        self.mac_val.setText(str(me.get("mac") or self.monitor.local_info.get("mac") or "—"))
        self.os_val.setText(str(me.get("os_name") or self.monitor.local_info.get("os") or "—"))

        active = _is_agent_service_active()
        if active is True:
            self.agent_val.setText("Active (lanpulse-agent.service)")
            self.agent_val.setStyleSheet("color: #22c55e;")
        elif active is False:
            self.agent_val.setText("Not running")
            self.agent_val.setStyleSheet("color: #ef4444;")
        else:
            self.agent_val.setText("Unknown")
            self.agent_val.setStyleSheet("color: #94a3b8;")

        has_secret = bool(self.monitor.effective_secret())
        if has_secret:
            self.paired_val.setText("Paired (cluster key loaded)")
            self.paired_val.setStyleSheet("color: #22c55e;")
        else:
            self.paired_val.setText("Unpaired (log out/in or paste key in Settings)")
            self.paired_val.setStyleSheet("color: #f59e0b;")

        wol_ok = bool(me.get("wol_enabled") or self.monitor.local_info.get("wol_enabled"))
        if wol_ok:
            self.wol_val.setText("Ready (magic packet enabled)")
            self.wol_val.setStyleSheet("color: #22c55e;")
        else:
            self.wol_val.setText("Check BIOS/NIC Wake-on-LAN settings")
            self.wol_val.setStyleSheet("color: #f59e0b;")

        if self.tray is not None:
            self.tray.refresh()

    def _on_state_transition(self, peer: PeerRecord, old_s: str, new_s: str) -> None:
        if self.tray is not None:
            self.tray.notify_transition(peer, old_s, new_s)
        if peer.is_self and new_s == "sleeping_soon":
            self.raise_dashboard()

    def _on_cancel_sleep(self, peer_id: str) -> None:
        def worker() -> None:
            res = self.monitor.cancel_peer_power(peer_id)
            msg = "Sleep cancelled." if res.get("ok") else f"Cancel failed: {res.get('error')}"
            self.bridge.status_message.emit(msg)

        threading.Thread(target=worker, daemon=True).start()

    def set_before_restart_callback(self, cb: Callable[[], None]) -> None:
        self._before_restart_cb = cb

    def current_update_dict(self) -> Optional[dict[str, str]]:
        return self._pending_update.to_dict() if self._pending_update is not None else None

    def _periodic_update_check(self) -> None:
        if self.monitor.config.check_updates_enabled:
            self.check_for_updates(manual=False)

    def check_for_updates(self, manual: bool = False) -> None:
        if self._update_check_running:
            return
        self._update_check_running = True
        if manual:
            self.status_bar.showMessage("Checking GitHub for updates…")

        def worker() -> None:
            result = check_for_update_detailed(timeout=5.0, respect_env=not manual)
            self.bridge.update_check_done.emit(result, manual)

        threading.Thread(target=worker, daemon=True, name="lanpulse-update-check").start()

    def _on_update_check_done(self, result: UpdateCheckResult, manual: bool) -> None:
        self._update_check_running = False
        if result.status == "update_available" and result.info is not None:
            self.set_available_update(result.info, prompt=True, manual=manual)
            return
        if manual:
            self.status_bar.showMessage(result.message)
            QtWidgets.QMessageBox.information(self, f"{APP_NAME} Updates", result.message)

    def set_available_update(
        self,
        info: UpdateInfo,
        prompt: bool = True,
        manual: bool = False,
    ) -> None:
        self._pending_update = info
        self.update_btn.setText(f"Update to v{info.latest}")
        self.update_btn.setVisible(True)
        self.status_bar.showMessage(f"{APP_NAME} v{info.latest} is available (current: v{info.current})")
        if self.tray is not None:
            self.tray.set_available_update(info)
        if not prompt:
            return
        if not manual and info.latest == self.monitor.config.skipped_version:
            return
        if manual or self.isVisible():
            self.open_update_dialog()
        elif self.tray is not None:
            self.tray.notify_update_available(info)

    def open_update_dialog(self) -> None:
        if self._pending_update is None:
            self.check_for_updates(manual=True)
            return
        self.raise_dashboard()
        dlg = UpdateDialog(
            self._pending_update,
            self.repo_dir,
            on_before_restart=self._before_restart_cb,
            parent=self,
        )
        exec_dialog(dlg)
        if dlg.skipped:
            self.monitor.config.skipped_version = self._pending_update.latest
            self.monitor.config.save()
            self.status_bar.showMessage(f"Skipped update prompt for v{self._pending_update.latest}.")

    def open_settings(self) -> None:
        dlg = SettingsDialog(
            self.monitor.config,
            self.repo_dir,
            self,
            on_check_updates=lambda: self.check_for_updates(manual=True),
        )
        if exec_dialog(dlg):
            new_cfg = dlg.result_config()
            if new_cfg is not None:
                role_changed = new_cfg.role != self.monitor.config.role
                self.monitor.reload_config(new_cfg)
                if new_cfg.check_updates_enabled:
                    self._update_timer.start(int(new_cfg.update_check_interval_hours) * 3600 * 1000)
                else:
                    self._update_timer.stop()
                self.refresh_status()
                if role_changed:
                    self.status_bar.showMessage("Settings saved. Restart LanPulse to switch mode.")
                else:
                    self.status_bar.showMessage("Settings saved.")

    def raise_dashboard(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: Any) -> None:
        if not self._quitting and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            return
        super().closeEvent(event)

    def quit_app(self) -> None:
        self._quitting = True
        self.monitor.stop()
        if self.tray is not None:
            self.tray.hide()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.quit()
