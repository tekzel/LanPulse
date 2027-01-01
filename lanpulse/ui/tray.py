"""System tray icon, dynamic peer context menu, and desktop notifications."""

from __future__ import annotations

import shutil
import subprocess
import time
from typing import Any

from lanpulse import STATE_LABELS, WAKEABLE_STATES
from lanpulse.monitor import LanPulseMonitor, PeerRecord
from lanpulse.qt_compat import QtCore, QtGui, QtWidgets, Signal, make_qaction
from lanpulse.updater import UpdateInfo


def build_tray_icon(has_sleeping_soon: bool = False, has_asleep: bool = False) -> QtGui.QIcon:
    """Render a crisp vector-like tray icon with optional state badge dot."""
    size = 64
    pix = QtGui.QPixmap(size, size)
    pix.fill(QtCore.Qt.GlobalColor.transparent if hasattr(QtCore.Qt, "GlobalColor") else QtCore.Qt.transparent)

    painter = QtGui.QPainter(pix)
    painter.setRenderHint(
        QtGui.QPainter.RenderHint.Antialiasing
        if hasattr(QtGui.QPainter, "RenderHint")
        else QtGui.QPainter.Antialiasing
    )

    # Rounded dark slate badge background
    bg_color = QtGui.QColor("#0f172a")
    painter.setBrush(bg_color)
    painter.setPen(QtGui.QPen(QtGui.QColor("#38bdf8"), 4))
    painter.drawRoundedRect(6, 6, 52, 52, 14, 14)

    # Pulse line
    pulse_pen = QtGui.QPen(QtGui.QColor("#38bdf8"), 4.5)
    cap = QtCore.Qt.PenCapStyle.RoundCap if hasattr(QtCore.Qt, "PenCapStyle") else QtCore.Qt.RoundCap
    join = QtCore.Qt.PenJoinStyle.RoundJoin if hasattr(QtCore.Qt, "PenJoinStyle") else QtCore.Qt.RoundJoin
    pulse_pen.setCapStyle(cap)
    pulse_pen.setJoinStyle(join)
    painter.setPen(pulse_pen)

    path = QtGui.QPainterPath()
    path.moveTo(12, 34)
    path.lineTo(22, 34)
    path.lineTo(28, 18)
    path.lineTo(36, 46)
    path.lineTo(42, 34)
    path.lineTo(52, 34)
    painter.drawPath(path)

    # Optional status dot
    if has_sleeping_soon:
        painter.setBrush(QtGui.QColor("#f59e0b"))
        painter.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), 3))
        painter.drawEllipse(42, 4, 18, 18)
    elif has_asleep:
        painter.setBrush(QtGui.QColor("#818cf8"))
        painter.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), 3))
        painter.drawEllipse(44, 6, 15, 15)

    painter.end()
    return QtGui.QIcon(pix)


class LanPulseTray(QtWidgets.QSystemTrayIcon):
    """System tray controller providing live peer menu and notifications."""

    show_dashboard_requested = Signal()
    open_settings_requested = Signal()
    open_event_log_requested = Signal()
    scan_requested = Signal()
    check_updates_requested = Signal()
    prompt_update_requested = Signal()
    quit_requested = Signal()
    wake_requested = Signal(str)
    sleep_requested = Signal(str)
    cancel_requested = Signal(str)
    launch_requested = Signal(str, str)

    def __init__(
        self,
        monitor: LanPulseMonitor,
        parent: QtCore.QObject | None = None,
        role: str = "server",
    ) -> None:
        super().__init__(build_tray_icon(), parent)
        self.monitor = monitor
        self.role = role
        self._pending_update: UpdateInfo | None = None
        self.menu = QtWidgets.QMenu()
        self.setContextMenu(self.menu)
        self.activated.connect(self._on_activated)
        self.refresh()

    def set_available_update(self, info: UpdateInfo | None) -> None:
        self._pending_update = info
        self.refresh()

    def _on_activated(self, reason: Any) -> None:
        trigger = (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger
            if hasattr(QtWidgets.QSystemTrayIcon, "ActivationReason")
            else QtWidgets.QSystemTrayIcon.Trigger
        )
        double_click = (
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick
            if hasattr(QtWidgets.QSystemTrayIcon, "ActivationReason")
            else QtWidgets.QSystemTrayIcon.DoubleClick
        )
        if reason in (trigger, double_click):
            self.show_dashboard_requested.emit()

    def refresh(self) -> None:
        if self.role == "client":
            self._refresh_client_menu()
            return

        peers = self.monitor.list_peers()
        summary = self.monitor.get_summary()
        has_soon = summary.get("sleeping_soon", 0) > 0
        has_asleep = (summary.get("asleep", 0) + summary.get("hibernating", 0)) > 0
        self.setIcon(build_tray_icon(has_sleeping_soon=has_soon, has_asleep=has_asleep))

        tip_lines = [
            f"LanPulse — {summary['awake']} awake · {summary['asleep']} asleep · {summary['off']} off"
        ]
        if has_soon:
            tip_lines.append("⚠ Sleep countdown active!")
        for p in peers[:6]:
            st = STATE_LABELS.get(str(p["state"]), str(p["state"]))
            tip_lines.append(f"• {p['display_name']}: {st}")
        self.setToolTip("\n".join(tip_lines))

        self.menu.clear()
        act_open = make_qaction("Open LanPulse Dashboard", self.menu)
        act_open.triggered.connect(self.show_dashboard_requested.emit)
        self.menu.addAction(act_open)

        act_scan = make_qaction("Scan Network", self.menu)
        act_scan.triggered.connect(self.scan_requested.emit)
        self.menu.addAction(act_scan)

        act_log = make_qaction("Activity Log…", self.menu)
        act_log.triggered.connect(self.open_event_log_requested.emit)
        self.menu.addAction(act_log)

        self.menu.addSeparator()

        if not peers:
            empty_act = make_qaction("(No devices discovered yet)", self.menu)
            empty_act.setEnabled(False)
            self.menu.addAction(empty_act)
        else:
            for peer in peers:
                self._add_peer_submenu(peer)

        self._append_footer_menu()

    def _refresh_client_menu(self) -> None:
        me = self.monitor.get_peer(self.monitor.self_id) or {}
        state = str(me.get("state") or "awake")
        name = str(me.get("display_name") or self.monitor.local_info.get("name") or "this PC")
        paired = bool(self.monitor.effective_secret())
        has_soon = state == "sleeping_soon"
        self.setIcon(build_tray_icon(has_sleeping_soon=has_soon, has_asleep=False))

        if has_soon:
            rem = max(0, int(round(float(me.get("countdown_until") or 0) - time.time())))
            st_label = f"Sleeping in {rem}s"
            self.setToolTip(f"LanPulse Client — {name}: {st_label}! Click to cancel.")
        else:
            st_label = STATE_LABELS.get(state, state.title())
            pair_lbl = "Paired" if paired else "Unpaired"
            self.setToolTip(f"LanPulse Client — {name}: {st_label} ({pair_lbl})")

        self.menu.clear()
        header_act = make_qaction(f"{name}  [{st_label}]", self.menu)
        header_act.setEnabled(False)
        self.menu.addAction(header_act)

        if has_soon:
            act_cancel = make_qaction(f"⚠ Cancel Sleep ({rem}s)", self.menu)
            act_cancel.triggered.connect(
                lambda _c=False, p=self.monitor.self_id: self.cancel_requested.emit(p)
            )
            self.menu.addAction(act_cancel)

        self.menu.addSeparator()
        act_open = make_qaction("Client Status", self.menu)
        act_open.triggered.connect(self.show_dashboard_requested.emit)
        self.menu.addAction(act_open)

        self._append_footer_menu()

    def _append_footer_menu(self) -> None:
        self.menu.addSeparator()
        if self._pending_update is not None:
            act_upd = make_qaction(f"Update to v{self._pending_update.latest}…", self.menu)
            act_upd.triggered.connect(self.prompt_update_requested.emit)
            self.menu.addAction(act_upd)
        else:
            act_chk = make_qaction("Check for Updates", self.menu)
            act_chk.triggered.connect(self.check_updates_requested.emit)
            self.menu.addAction(act_chk)

        act_settings = make_qaction("Settings…", self.menu)
        act_settings.triggered.connect(self.open_settings_requested.emit)
        self.menu.addAction(act_settings)

        act_quit = make_qaction("Quit LanPulse", self.menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        self.menu.addAction(act_quit)

    def _add_peer_submenu(self, peer: dict[str, Any]) -> None:
        pid = str(peer["id"])
        name = str(peer["display_name"])
        state = str(peer["state"])
        st_label = STATE_LABELS.get(state, state.title())
        if state == "sleeping_soon":
            rem = max(0, int(round(float(peer.get("countdown_until") or 0) - time.time())))
            st_label = f"Sleeping in {rem}s"
        flags = ""
        if bool(peer.get("managed", False)) and not bool(peer.get("paired", False)):
            flags += "  [UNPD]"
        if int(peer.get("updates_available") or 0) > 0:
            flags += "  [UPD]"
        if bool(peer.get("reboot_required", False)):
            flags += "  [RBT]"
        sub = self.menu.addMenu(f"{name}  [{st_label}]{flags}")

        can_control = bool(peer.get("managed") and peer.get("paired"))
        if state == "sleeping_soon":
            act_cancel = make_qaction("Cancel Sleep", sub)
            act_cancel.setEnabled(can_control)
            act_cancel.triggered.connect(lambda _c=False, p=pid: self.cancel_requested.emit(p))
            sub.addAction(act_cancel)
        elif state in WAKEABLE_STATES:
            act_wake = make_qaction("Wake (WoL)", sub)
            act_wake.setEnabled(bool(peer.get("mac")))
            act_wake.triggered.connect(lambda _c=False, p=pid: self.wake_requested.emit(p))
            sub.addAction(act_wake)
        elif state == "awake":
            delay = self.monitor.config.sleep_delay_sec
            lbl = f"Sleep ({delay}s delay)" if delay > 0 else "Sleep Now"
            act_sleep = make_qaction(lbl, sub)
            act_sleep.setEnabled(can_control)
            act_sleep.triggered.connect(lambda _c=False, p=pid: self.sleep_requested.emit(p))
            sub.addAction(act_sleep)

        if state == "awake" and peer.get("ip") and not peer.get("is_self"):
            svc_set = {str(s).lower() for s in (peer.get("services") or [])}
            has_ssh = "ssh" in svc_set
            has_files = ("sftp" in svc_set) or ("smb" in svc_set) or bool(peer.get("share_url"))
            has_rdp = "rdp" in svc_set
            has_web = bool(peer.get("web_url"))
            if has_ssh or has_files or has_rdp or has_web:
                sub.addSeparator()
            if has_ssh:
                act_ssh = make_qaction("SSH Terminal", sub)
                act_ssh.triggered.connect(lambda _c=False, p=pid: self.launch_requested.emit(p, "ssh"))
                sub.addAction(act_ssh)
            if has_files:
                act_files = make_qaction("Open Shared Folder", sub)
                act_files.triggered.connect(lambda _c=False, p=pid: self.launch_requested.emit(p, "files"))
                sub.addAction(act_files)
            if has_rdp:
                act_rdp = make_qaction("Connect via RDP", sub)
                act_rdp.triggered.connect(lambda _c=False, p=pid: self.launch_requested.emit(p, "rdp"))
                sub.addAction(act_rdp)
            if has_web:
                act_web = make_qaction("Open Web UI", sub)
                act_web.triggered.connect(lambda _c=False, p=pid: self.launch_requested.emit(p, "web"))
                sub.addAction(act_web)

    def notify_transition(self, peer: PeerRecord, old_state: str, new_state: str) -> None:
        cfg = self.monitor.config
        if not cfg.notify_enabled or peer.muted:
            return
        if new_state == "sleeping_soon":
            if not cfg.notify_on_sleep_warning:
                return
            rem = max(0, int(round(peer.countdown_until - time.time())))
            if peer.is_self:
                self._send_notification(
                    "LanPulse — Sleep Countdown",
                    f"Remote sleep requested. Sleeping in {rem}s. Click to open and cancel.",
                    urgent=True,
                )
            elif not cfg.notify_pinned_only or peer.pinned:
                self._send_notification(
                    "LanPulse",
                    f"{peer.display_name} will sleep in {rem}s.",
                )
            return
        if peer.is_self:
            return
        if cfg.notify_pinned_only and not peer.pinned:
            return
        if new_state == "awake" and cfg.notify_on_awake and old_state != "sleeping_soon":
            self._send_notification("LanPulse", f"{peer.display_name} is now Awake.")
        elif new_state in ("asleep", "hibernating") and cfg.notify_on_asleep:
            label = "hibernating" if new_state == "hibernating" else "asleep"
            self._send_notification("LanPulse", f"{peer.display_name} went {label}.")
        elif new_state == "off" and cfg.notify_on_off:
            self._send_notification("LanPulse", f"{peer.display_name} shut down.")
        elif new_state == "offline" and cfg.notify_on_offline:
            self._send_notification("LanPulse", f"{peer.display_name} went offline unexpectedly.")

    def notify_update_available(self, info: UpdateInfo) -> None:
        self._send_notification(
            "LanPulse Update Available",
            f"LanPulse v{info.latest} is available (current: v{info.current}). Open LanPulse to update.",
        )

    def _send_notification(self, title: str, body: str, urgent: bool = False) -> None:
        # Prefer notify-send when available for crisp KDE Plasma 6 notifications
        if shutil.which("notify-send"):
            urgency = "critical" if urgent else "normal"
            try:
                subprocess.Popen(
                    ["notify-send", "-a", "LanPulse", "-i", "org.tekzel.lanpulse", "-u", urgency, title, body],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                pass
        icon_type = (
            (QtWidgets.QSystemTrayIcon.MessageIcon.Warning if urgent else QtWidgets.QSystemTrayIcon.MessageIcon.Information)
            if hasattr(QtWidgets.QSystemTrayIcon, "MessageIcon")
            else (QtWidgets.QSystemTrayIcon.Warning if urgent else QtWidgets.QSystemTrayIcon.Information)
        )
        if self.isSystemTrayAvailable():
            self.showMessage(title, body, icon_type, 8000 if urgent else 4500)
