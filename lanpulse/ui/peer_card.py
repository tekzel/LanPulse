"""Peer card widget displaying live 3-state status, countdown, power, and quick-launch."""

from __future__ import annotations

import time
from typing import Any

from lanpulse import STATE_LABELS, WAKEABLE_STATES
from lanpulse.qt_compat import QtCore, QtGui, QtWidgets, Signal, make_qaction

STATE_COLORS = {
    "awake": "#22c55e",
    "sleeping_soon": "#f59e0b",
    "asleep": "#818cf8",
    "hibernating": "#6366f1",
    "waking": "#06b6d4",
    "rebooting": "#f59e0b",
    "off": "#ef4444",
    "offline": "#64748b",
}


def format_relative_time(ts: float, now: float | None = None) -> str:
    if not ts or ts <= 0:
        return "never"
    current = time.time() if now is None else now
    diff = max(0, int(current - ts))
    if diff < 5:
        return "just now"
    if diff < 60:
        return f"{diff}s ago"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h ago"
    return f"{diff // 86400}d ago"


def format_uptime(seconds: int) -> str:
    if seconds <= 0:
        return ""
    mins = seconds // 60
    hours = mins // 60
    days = hours // 24
    if days > 0:
        return f"{days}d {hours % 24}h"
    if hours > 0:
        return f"{hours}h {mins % 60}m"
    return f"{mins}m"


class FlagBadge(QtWidgets.QWidget):
    """Compact left-pointing graphical flag badge (e.g. yellow UPD or amber RBT)."""

    def __init__(
        self,
        text: str,
        fill_hex: str,
        border_hex: str,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._fill = QtGui.QColor(fill_hex)
        self._border = QtGui.QColor(border_hex)
        self._text_color = QtGui.QColor("#0f172a")
        self._tip_width = 6.0

        f = self.font()
        f.setPointSize(7 if f.pointSize() > 0 else 7)
        f.setBold(True)
        self._font = f
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed
            if hasattr(QtWidgets.QSizePolicy, "Policy")
            else QtWidgets.QSizePolicy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed
            if hasattr(QtWidgets.QSizePolicy, "Policy")
            else QtWidgets.QSizePolicy.Fixed,
        )
        self.updateGeometry()

    def sizeHint(self) -> QtCore.QSize:
        fm = QtGui.QFontMetrics(self._font)
        tw = fm.horizontalAdvance(self._text) if hasattr(fm, "horizontalAdvance") else fm.width(self._text)
        return QtCore.QSize(int(self._tip_width + tw + 11), max(18, fm.height() + 4))

    def minimumSizeHint(self) -> QtCore.QSize:
        return self.sizeHint()

    def paintEvent(self, _event: Any) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(
            QtGui.QPainter.RenderHint.Antialiasing
            if hasattr(QtGui.QPainter, "RenderHint")
            else QtGui.QPainter.Antialiasing
        )
        w = float(self.width())
        h = float(self.height())
        if w <= 2 or h <= 2:
            painter.end()
            return
        tip = self._tip_width
        r = 3.0
        path = QtGui.QPainterPath()
        path.moveTo(1.0, h / 2.0)
        path.lineTo(tip, 1.0)
        path.lineTo(w - 1.0 - r, 1.0)
        path.quadTo(w - 1.0, 1.0, w - 1.0, 1.0 + r)
        path.lineTo(w - 1.0, h - 1.0 - r)
        path.quadTo(w - 1.0, h - 1.0, w - 1.0 - r, h - 1.0)
        path.lineTo(tip, h - 1.0)
        path.closeSubpath()

        painter.setBrush(self._fill)
        painter.setPen(QtGui.QPen(self._border, 1.0))
        painter.drawPath(path)

        painter.setFont(self._font)
        painter.setPen(self._text_color)
        align_center = (
            QtCore.Qt.AlignmentFlag.AlignCenter
            if hasattr(QtCore.Qt, "AlignmentFlag")
            else QtCore.Qt.AlignCenter
        )
        painter.drawText(QtCore.QRectF(tip, 0.0, w - tip - 1.0, h), align_center, self._text)
        painter.end()


class PeerCard(QtWidgets.QFrame):
    """Compact status card for a single networked computer."""

    wake_requested = Signal(str)
    sleep_requested = Signal(str)
    cancel_requested = Signal(str)
    reboot_requested = Signal(str)
    shutdown_requested = Signal(str)
    launch_requested = Signal(str, str)
    edit_requested = Signal(str)
    identify_requested = Signal(str)
    details_requested = Signal(str)
    pin_toggled = Signal(str, bool)

    def __init__(
        self,
        peer: dict[str, Any],
        sleep_delay_sec: int = 15,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.peer = peer
        self.peer_id = str(peer.get("id") or "")
        self._sleep_delay_sec = sleep_delay_sec

        self.setObjectName("PeerCard")
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel if hasattr(QtWidgets.QFrame, "Shape") else QtWidgets.QFrame.StyledPanel)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding if hasattr(QtWidgets.QSizePolicy, "Policy") else QtWidgets.QSizePolicy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed if hasattr(QtWidgets.QSizePolicy, "Policy") else QtWidgets.QSizePolicy.Fixed,
        )

        self._build_ui()
        self.update_peer(peer, sleep_delay_sec)

    def _build_ui(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)

        # Header row: status dot + name + state pill
        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(8)

        self.dot_label = QtWidgets.QLabel("●")
        font_dot = self.dot_label.font()
        font_dot.setPointSize(11)
        self.dot_label.setFont(font_dot)
        top_row.addWidget(self.dot_label)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(1)
        name_row = QtWidgets.QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)
        self.name_label = QtWidgets.QLabel()
        name_font = self.name_label.font()
        name_font.setPointSize(11)
        name_font.setBold(True)
        self.name_label.setFont(name_font)
        name_row.addWidget(self.name_label)

        self.unpd_flag = FlagBadge("UNPD", "#38bdf8", "#0284c7", self)
        self.unpd_flag.setVisible(False)
        name_row.addWidget(self.unpd_flag)

        self.upd_flag = FlagBadge("UPD", "#facc15", "#ca8a04", self)
        self.upd_flag.setVisible(False)
        name_row.addWidget(self.upd_flag)

        self.rbt_flag = FlagBadge("RBT", "#fb923c", "#c2410c", self)
        self.rbt_flag.setVisible(False)
        name_row.addWidget(self.rbt_flag)

        name_row.addStretch(1)
        title_col.addLayout(name_row)

        self.meta_label = QtWidgets.QLabel()
        meta_font = self.meta_label.font()
        meta_font.setPointSize(8)
        self.meta_label.setFont(meta_font)
        self.meta_label.setStyleSheet("color: #94a3b8;")
        title_col.addWidget(self.meta_label)

        top_row.addLayout(title_col, 1)

        self.state_pill = QtWidgets.QLabel()
        self.state_pill.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter if hasattr(QtCore.Qt, "AlignmentFlag") else QtCore.Qt.AlignCenter)
        pill_font = self.state_pill.font()
        pill_font.setPointSize(8)
        pill_font.setBold(True)
        self.state_pill.setFont(pill_font)
        top_row.addWidget(self.state_pill)

        outer.addLayout(top_row)

        # Sub-info / countdown banner
        self.status_detail = QtWidgets.QLabel()
        detail_font = self.status_detail.font()
        detail_font.setPointSize(8)
        self.status_detail.setFont(detail_font)
        self.status_detail.setStyleSheet("color: #cbd5e1;")
        outer.addWidget(self.status_detail)

        # Action row: primary power button + power menu + quick launch + edit
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(6)

        self.primary_btn = QtWidgets.QPushButton()
        self.primary_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor if hasattr(QtCore.Qt, "CursorShape") else QtCore.Qt.PointingHandCursor)
        self.primary_btn.clicked.connect(self._on_primary_clicked)
        btn_row.addWidget(self.primary_btn)

        self.power_menu_btn = QtWidgets.QToolButton()
        self.power_menu_btn.setText("Power ▾")
        self.power_menu_btn.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup
            if hasattr(QtWidgets.QToolButton, "ToolButtonPopupMode")
            else QtWidgets.QToolButton.InstantPopup
        )
        self.power_menu = QtWidgets.QMenu(self.power_menu_btn)
        self.act_reboot = make_qaction("Reboot…", self)
        self.act_reboot.triggered.connect(lambda: self.reboot_requested.emit(self.peer_id))
        self.act_shutdown = make_qaction("Shutdown…", self)
        self.act_shutdown.triggered.connect(lambda: self.shutdown_requested.emit(self.peer_id))
        self.power_menu.addAction(self.act_reboot)
        self.power_menu.addAction(self.act_shutdown)
        self.power_menu_btn.setMenu(self.power_menu)
        btn_row.addWidget(self.power_menu_btn)

        btn_row.addStretch(1)

        self.ssh_btn = QtWidgets.QPushButton("SSH")
        self.ssh_btn.setToolTip("Open SSH terminal")
        self.ssh_btn.clicked.connect(lambda: self.launch_requested.emit(self.peer_id, "ssh"))
        btn_row.addWidget(self.ssh_btn)

        self.files_btn = QtWidgets.QPushButton("Files")
        self.files_btn.setToolTip("Browse shared folder (SFTP / SMB)")
        self.files_btn.clicked.connect(lambda: self.launch_requested.emit(self.peer_id, "files"))
        btn_row.addWidget(self.files_btn)

        self.web_btn = QtWidgets.QPushButton("Web")
        self.web_btn.setToolTip("Open device web interface in browser")
        self.web_btn.clicked.connect(lambda: self.launch_requested.emit(self.peer_id, "web"))
        btn_row.addWidget(self.web_btn)

        self.identify_btn = QtWidgets.QPushButton("Identify")
        self.identify_btn.setToolTip("Scan vendor, hostname, NetBIOS, mDNS, and open ports")
        self.identify_btn.clicked.connect(lambda: self.identify_requested.emit(self.peer_id))
        btn_row.addWidget(self.identify_btn)

        self.rdp_btn = QtWidgets.QPushButton("RDP")
        self.rdp_btn.setToolTip("Connect via Remote Desktop (RDP)")
        self.rdp_btn.clicked.connect(lambda: self.launch_requested.emit(self.peer_id, "rdp"))
        btn_row.addWidget(self.rdp_btn)

        self.vnc_btn = QtWidgets.QPushButton("VNC")
        self.vnc_btn.setToolTip("Connect via VNC")
        self.vnc_btn.clicked.connect(lambda: self.launch_requested.emit(self.peer_id, "vnc"))
        btn_row.addWidget(self.vnc_btn)

        self.pin_btn = QtWidgets.QToolButton()
        self.pin_btn.setCursor(
            QtCore.Qt.CursorShape.PointingHandCursor
            if hasattr(QtCore.Qt, "CursorShape")
            else QtCore.Qt.PointingHandCursor
        )
        self.pin_btn.clicked.connect(
            lambda: self.pin_toggled.emit(self.peer_id, not bool(self.peer.get("pinned", False)))
        )
        btn_row.addWidget(self.pin_btn)

        self.details_btn = QtWidgets.QToolButton()
        self.details_btn.setText("ℹ")
        self.details_btn.setToolTip("View device details / hide")
        self.details_btn.clicked.connect(lambda: self.details_requested.emit(self.peer_id))
        btn_row.addWidget(self.details_btn)

        self.edit_btn = QtWidgets.QToolButton()
        self.edit_btn.setText("✎")
        self.edit_btn.setToolTip("Edit device")
        self.edit_btn.clicked.connect(lambda: self.edit_requested.emit(self.peer_id))
        btn_row.addWidget(self.edit_btn)

        outer.addLayout(btn_row)

    def _on_primary_clicked(self) -> None:
        state = str(self.peer.get("state") or "offline")
        if state == "sleeping_soon":
            self.cancel_requested.emit(self.peer_id)
        elif state in WAKEABLE_STATES:
            self.wake_requested.emit(self.peer_id)
        elif state == "awake":
            self.sleep_requested.emit(self.peer_id)

    def update_peer(self, peer: dict[str, Any], sleep_delay_sec: int = 15) -> None:
        self.peer = peer
        self._sleep_delay_sec = sleep_delay_sec
        state = str(peer.get("state") or "offline")
        color = STATE_COLORS.get(state, "#64748b")
        is_self = bool(peer.get("is_self", False))
        managed = bool(peer.get("managed", False))
        paired = bool(peer.get("paired", False))
        pinned = bool(peer.get("pinned", False))

        name = str(peer.get("display_name") or peer.get("name") or peer.get("id"))
        badges: list[str] = []
        if is_self:
            badges.append("This PC")
        if pinned:
            badges.append("★")
        self.name_label.setText(f"{name}  ({' · '.join(badges)})" if badges else name)

        self.unpd_flag.setVisible(managed and not paired)
        self.unpd_flag.setToolTip(
            "Agent detected, but pairing key does not match — open Settings → Pairing & Security "
            "on that PC and apply the shared pairing password"
        )

        upd_cnt = int(peer.get("updates_available") or 0)
        upd_sum = str(peer.get("updates_summary") or "")
        rbt_req = bool(peer.get("reboot_required", False))
        self.upd_flag.setVisible(upd_cnt > 0)
        self.upd_flag.setToolTip(upd_sum or f"{upd_cnt} pending system update(s)")
        self.rbt_flag.setVisible(rbt_req)
        self.rbt_flag.setToolTip("System reboot required to finish applying updates")

        meta_parts: list[str] = []
        if peer.get("ip"):
            meta_parts.append(str(peer["ip"]))
        if peer.get("mac"):
            meta_parts.append(str(peer["mac"]))
        if peer.get("os_name"):
            meta_parts.append(str(peer["os_name"]))
        self.meta_label.setText("  •  ".join(meta_parts) or "No network metadata")

        self.dot_label.setStyleSheet(f"color: {color};")
        pill_text = STATE_LABELS.get(state, state.title())
        if state == "sleeping_soon":
            rem = self.countdown_remaining()
            pill_text = f"Sleeping in {rem}s"
        self.state_pill.setText(f"  {pill_text}  ")
        self.state_pill.setStyleSheet(
            f"background-color: {color}26; color: {color}; border: 1px solid {color}66;"
            "border-radius: 9px; padding: 2px 8px;"
        )

        # Detail line
        details: list[str] = []
        if state == "sleeping_soon":
            req = str(peer.get("requester") or "")
            rem = self.countdown_remaining()
            who = f" (requested by {req})" if req else ""
            details.append(f"Suspending in {rem}s{who}")
        elif state == "awake":
            up = format_uptime(int(peer.get("uptime_sec") or 0))
            if up:
                details.append(f"Up {up}")
            services = peer.get("services") or []
            if services:
                details.append(f"Services: {', '.join(s.upper() for s in services)}")
        else:
            changed = float(peer.get("state_changed_at") or 0.0)
            details.append(f"{STATE_LABELS.get(state, state)} {format_relative_time(changed)}")

        if peer.get("wol_enabled"):
            details.append("WoL ready")
        if managed:
            details.append("Paired" if paired else "Agent (unpaired)")
        else:
            dev_type = str(peer.get("device_type") or "")
            vendor = str(peer.get("vendor") or "")
            if dev_type:
                details.append(dev_type)
            if vendor and vendor.lower() not in dev_type.lower():
                details.append(vendor)
            http_title = str(peer.get("http_title") or "")
            if http_title and http_title.lower() not in name.lower():
                details.append(f"Web: {http_title}")
            if not dev_type and not vendor:
                details.append("Unmanaged (ping/WoL)")
        self.status_detail.setText("  ·  ".join(details))

        # Contextual button state
        can_control = managed and paired
        if state == "sleeping_soon":
            self.primary_btn.setText("Cancel Sleep")
            self.primary_btn.setEnabled(can_control)
            self.primary_btn.setStyleSheet(
                "QPushButton { background-color: #f59e0b; color: #0f172a; font-weight: bold;"
                "border-radius: 6px; padding: 5px 12px; }"
                "QPushButton:hover { background-color: #fbbf24; }"
            )
            self.primary_btn.setVisible(True)
            self.power_menu_btn.setVisible(False)
            self.power_menu_btn.setEnabled(False)
        elif state in WAKEABLE_STATES:
            has_mac = bool(peer.get("mac"))
            self.primary_btn.setText("Wake")
            self.primary_btn.setVisible(has_mac)
            self.primary_btn.setEnabled(has_mac)
            self.primary_btn.setToolTip("" if has_mac else "MAC address required for WoL")
            self.primary_btn.setStyleSheet(
                "QPushButton { background-color: #2563eb; color: #ffffff; font-weight: bold;"
                "border-radius: 6px; padding: 5px 14px; }"
                "QPushButton:hover { background-color: #3b82f6; }"
                "QPushButton:disabled { background-color: #334155; color: #94a3b8; }"
            )
            self.power_menu_btn.setVisible(False)
            self.power_menu_btn.setEnabled(False)
        elif state == "awake":
            label = f"Sleep ({sleep_delay_sec}s)" if sleep_delay_sec > 0 else "Sleep Now"
            self.primary_btn.setText(label)
            self.primary_btn.setVisible(managed)
            self.primary_btn.setEnabled(can_control)
            self.primary_btn.setToolTip(
                "Start cancellable remote sleep countdown"
                if can_control
                else "Install lanpulse-agent and pair secret to enable remote sleep"
            )
            self.primary_btn.setStyleSheet(
                "QPushButton { background-color: #4f46e5; color: #ffffff; font-weight: bold;"
                "border-radius: 6px; padding: 5px 12px; }"
                "QPushButton:hover { background-color: #6366f1; }"
                "QPushButton:disabled { background-color: #334155; color: #94a3b8; }"
            )
            self.power_menu_btn.setVisible(can_control)
            self.power_menu_btn.setEnabled(can_control)
        else:
            self.primary_btn.setText(STATE_LABELS.get(state, state.title()))
            self.primary_btn.setVisible(True)
            self.primary_btn.setEnabled(False)
            self.primary_btn.setStyleSheet(
                "QPushButton { background-color: #334155; color: #cbd5e1; font-weight: bold;"
                "border-radius: 6px; padding: 5px 12px; }"
            )
            self.power_menu_btn.setVisible(False)
            self.power_menu_btn.setEnabled(False)

        online = state in ("awake", "sleeping_soon") and bool(peer.get("ip")) and not is_self
        svc_set = {str(s).lower() for s in (peer.get("services") or [])}
        has_ssh = "ssh" in svc_set
        has_files = ("sftp" in svc_set) or ("smb" in svc_set) or bool(peer.get("share_url"))
        has_rdp = "rdp" in svc_set
        has_vnc = "vnc" in svc_set
        has_web = bool(peer.get("web_url"))

        self.ssh_btn.setVisible(has_ssh and not is_self)
        self.ssh_btn.setEnabled(online and has_ssh)
        self.files_btn.setVisible(has_files and not is_self)
        self.files_btn.setEnabled(online and has_files)
        self.rdp_btn.setVisible(has_rdp and not is_self)
        self.rdp_btn.setEnabled(online and has_rdp)
        self.vnc_btn.setVisible(has_vnc and not is_self)
        self.vnc_btn.setEnabled(online and has_vnc)
        self.web_btn.setVisible(has_web and not is_self)
        self.web_btn.setEnabled(online and has_web)
        self.identify_btn.setVisible(not managed and not is_self)
        self.identify_btn.setEnabled(bool(peer.get("ip")))

        self.pin_btn.setVisible(not is_self)
        self.pin_btn.setText("★" if pinned else "☆")
        self.pin_btn.setToolTip(
            "Unpin from top Pinned section" if pinned else "Pin to top Pinned section"
        )
        self.pin_btn.setStyleSheet(
            "QToolButton { color: #f59e0b; border: 1px solid #f59e0b66; }"
            if pinned
            else "QToolButton { color: #94a3b8; }"
        )

        border_color = color if state == "sleeping_soon" else "#334155"
        self.setStyleSheet(
            f"#PeerCard {{ background-color: #1e293b; border: 1px solid {border_color}; border-radius: 10px; }}"
        )

    def countdown_remaining(self) -> int:
        until = float(self.peer.get("countdown_until") or 0.0)
        if until <= 0:
            return 0
        return max(0, int(round(until - time.time())))

    def refresh_countdown(self) -> None:
        if str(self.peer.get("state")) == "sleeping_soon":
            self.update_peer(self.peer, self._sleep_delay_sec)
