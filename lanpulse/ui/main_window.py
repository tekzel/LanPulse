"""Main Qt Dashboard window for LanPulse."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from lanpulse import APP_NAME, VERSION
from lanpulse.launchers import launch_action
from lanpulse.monitor import LanPulseMonitor, PeerRecord
from lanpulse.qt_compat import QtCore, QtWidgets, Signal, Slot, exec_dialog
from lanpulse.ui.details_dialog import DeviceDetailsDialog
from lanpulse.ui.event_log_dialog import EventLogDialog
from lanpulse.ui.peer_card import PeerCard
from lanpulse.ui.settings_dialog import PeerEditDialog, SettingsDialog
from lanpulse.ui.tray import LanPulseTray, build_tray_icon
from lanpulse.ui.update_dialog import UpdateDialog
from lanpulse.updater import (
    UpdateCheckResult,
    UpdateInfo,
    check_for_update_detailed,
    cleanup_panel_widgets_once,
)


class MonitorBridge(QtCore.QObject):
    """Marshals background monitor/API callbacks onto the Qt GUI thread."""

    peers_changed = Signal()
    state_transition = Signal(object, str, str)
    show_ui_requested = Signal()
    status_message = Signal(str)
    scan_done = Signal(str)
    update_check_done = Signal(object, bool)
    check_update_requested = Signal()
    prompt_update_requested = Signal()


class CollapsibleBranch(QtWidgets.QWidget):
    """Collapsible tree branch holding PeerCard widgets with subtle left tree guide."""

    def __init__(
        self,
        group_key: str,
        title: str,
        expanded: bool = True,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.group_key = group_key
        self._title = title
        self._expanded = bool(expanded)
        self._total = 0
        self._awake = 0
        self._card_ids: list[str] = []

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self.header_btn = QtWidgets.QPushButton(self)
        self.header_btn.setObjectName("BranchHeader")
        self.header_btn.setCheckable(True)
        self.header_btn.setChecked(self._expanded)
        self.header_btn.setCursor(
            QtCore.Qt.CursorShape.PointingHandCursor
            if hasattr(QtCore.Qt, "CursorShape")
            else QtCore.Qt.PointingHandCursor
        )
        self.header_btn.toggled.connect(self.set_expanded)
        outer.addWidget(self.header_btn)

        self.body = QtWidgets.QWidget(self)
        self.body.setObjectName("BranchBody")
        self.body.setVisible(self._expanded)
        self.body_layout = QtWidgets.QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 2, 0, 4)
        self.body_layout.setSpacing(8)
        outer.addWidget(self.body)

        self._update_header_text()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        was_blocked = self.header_btn.blockSignals(True)
        self.header_btn.setChecked(self._expanded)
        self.header_btn.blockSignals(was_blocked)
        self.body.setVisible(self._expanded)
        self._update_header_text()

    def set_counts(self, total: int, awake: int) -> None:
        self._total = int(total)
        self._awake = int(awake)
        self._update_header_text()

    def _update_header_text(self) -> None:
        chevron = "▾" if self._expanded else "▸"
        if self._total > 0:
            self.header_btn.setText(f"{chevron}  {self._title}  ({self._total} · {self._awake} awake)")
        else:
            self.header_btn.setText(f"{chevron}  {self._title}  (0)")

    @property
    def card_ids(self) -> list[str]:
        return list(self._card_ids)

    def sync_cards(self, ordered_ids: list[str], cards_by_id: dict[str, PeerCard]) -> bool:
        """Update child PeerCard order only when changed to avoid scroll/layout churn."""
        if ordered_ids == self._card_ids:
            return False
        ordered_set = set(ordered_ids)
        while self.body_layout.count() > 0:
            item = self.body_layout.takeAt(0)
            w = item.widget()
            if w is not None and getattr(w, "peer_id", None) not in ordered_set:
                w.hide()
        for pid in ordered_ids:
            card = cards_by_id.get(pid)
            if card is not None:
                self.body_layout.addWidget(card)
                card.show()
        self._card_ids = list(ordered_ids)
        return True


class MainWindow(QtWidgets.QMainWindow):
    """LanPulse dashboard window with summary filters, peer cards, and tray integration."""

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
        self._filter = "all"
        self._cards: dict[str, PeerCard] = {}
        self._pending_update: Optional[UpdateInfo] = None
        self._update_check_running = False
        self._before_restart_cb: Optional[Callable[[], None]] = None
        self._event_log_dialog: Optional[EventLogDialog] = None

        self.setWindowTitle(f"{APP_NAME} v{VERSION} — Network Monitor & WoL")
        self.setWindowIcon(build_tray_icon())
        self.resize(760, 540)

        self.bridge = MonitorBridge(self)
        self.bridge.peers_changed.connect(self.refresh_peers)
        self.bridge.state_transition.connect(self._on_state_transition)
        self.bridge.show_ui_requested.connect(self.raise_dashboard)
        self.bridge.status_message.connect(lambda msg: self.status_bar.showMessage(msg))
        self.bridge.scan_done.connect(self._on_scan_done)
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
            self.tray = LanPulseTray(self.monitor, self)
            self.tray.show_dashboard_requested.connect(self.raise_dashboard)
            self.tray.open_settings_requested.connect(self.open_settings)
            self.tray.open_event_log_requested.connect(self.open_event_log)
            self.tray.scan_requested.connect(self.scan_network)
            self.tray.check_updates_requested.connect(lambda: self.check_for_updates(manual=True))
            self.tray.prompt_update_requested.connect(self.open_update_dialog)
            self.tray.quit_requested.connect(self.quit_app)
            self.tray.wake_requested.connect(self._on_wake)
            self.tray.sleep_requested.connect(self._on_sleep)
            self.tray.cancel_requested.connect(self._on_cancel_sleep)
            self.tray.launch_requested.connect(self._on_launch)
            self.tray.show()

        # 1-second timer to keep sleeping_soon countdown labels ticking smoothly
        self._countdown_timer = QtCore.QTimer(self)
        self._countdown_timer.setInterval(1000)
        self._countdown_timer.timeout.connect(self._tick_countdowns)
        self._countdown_timer.start()

        # Periodic update check timer
        self._update_timer = QtCore.QTimer(self)
        self._update_timer.setInterval(
            int(self.monitor.config.update_check_interval_hours) * 3600 * 1000
        )
        self._update_timer.timeout.connect(self._periodic_update_check)
        if self.monitor.config.check_updates_enabled and not skip_update_check:
            self._update_timer.start()
            QtCore.QTimer.singleShot(1500, lambda: self.check_for_updates(manual=False))

        if enable_tray and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QtCore.QTimer.singleShot(2500, self._schedule_panel_cleanup_once)

        self.refresh_peers()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QMainWindow, QWidget#Root { background-color: #0f172a; color: #f8fafc; }"
            "QScrollArea { background-color: transparent; border: none; }"
            "QWidget#CardContainer { background-color: transparent; }"
            "QPushButton { background-color: #1e293b; color: #e2e8f0; border: 1px solid #334155;"
            "border-radius: 6px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #334155; }"
            "QToolButton { background-color: #1e293b; color: #e2e8f0; border: 1px solid #334155;"
            "border-radius: 6px; padding: 5px 8px; }"
            "QToolButton:hover { background-color: #334155; }"
            "QPushButton#BranchHeader { background-color: #162033; color: #e2e8f0; border: 1px solid #293548;"
            "border-radius: 7px; padding: 7px 12px; text-align: left; font-weight: bold; }"
            "QPushButton#BranchHeader:hover { background-color: #1e293b; border-color: #475569; }"
            "QWidget#BranchBody { border-left: 2px solid #334155; margin-left: 10px; }"
            "QStatusBar { background-color: #0b1120; color: #94a3b8; border-top: 1px solid #1e293b; }"
        )

        central = QtWidgets.QWidget()
        central.setObjectName("Root")
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(12)

        # Header row
        header = QtWidgets.QHBoxLayout()
        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(1)
        title = QtWidgets.QLabel(f"{APP_NAME}")
        tf = title.font()
        tf.setPointSize(15)
        tf.setBold(True)
        title.setFont(tf)
        subtitle = QtWidgets.QLabel("Peer-to-peer LAN state monitor, Wake-on-LAN & remote power")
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

        self.identify_all_btn = QtWidgets.QPushButton("Identify Unknown")
        self.identify_all_btn.setToolTip("Scan unmanaged devices for vendor, hostname, type & ports")
        self.identify_all_btn.clicked.connect(self.identify_all_unknown)
        header.addWidget(self.identify_all_btn)

        self.scan_btn = QtWidgets.QPushButton("Scan LAN")
        self.scan_btn.clicked.connect(self.scan_network)
        header.addWidget(self.scan_btn)

        self.event_log_btn = QtWidgets.QPushButton("Activity Log")
        self.event_log_btn.setToolTip("View logged peer state transitions (awake, asleep, off, offline)")
        self.event_log_btn.clicked.connect(self.open_event_log)
        header.addWidget(self.event_log_btn)

        add_btn = QtWidgets.QPushButton("+ Add Device")
        add_btn.clicked.connect(self.add_device)
        header.addWidget(add_btn)

        settings_btn = QtWidgets.QPushButton("Settings")
        settings_btn.clicked.connect(self.open_settings)
        header.addWidget(settings_btn)
        layout.addLayout(header)

        # Filter pills row
        filter_row = QtWidgets.QHBoxLayout()
        filter_row.setSpacing(6)
        self._filter_btns: dict[str, QtWidgets.QPushButton] = {}
        for key, label in (
            ("all", "All"),
            ("awake", "Awake"),
            ("asleep", "Asleep"),
            ("off", "Off"),
            ("offline", "Offline"),
            ("hidden", "Hidden"),
        ):
            btn = QtWidgets.QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(key == "all")
            btn.clicked.connect(lambda _c=False, k=key: self._set_filter(k))
            if key == "hidden":
                btn.setVisible(False)
            self._filter_btns[key] = btn
            filter_row.addWidget(btn)
        filter_row.addStretch(1)
        self.secret_badge = QtWidgets.QLabel()
        self.secret_badge.setStyleSheet("font-size: 8.5pt;")
        filter_row.addWidget(self.secret_badge)
        layout.addLayout(filter_row)

        # Scroll area for collapsible 4-branch peer tree
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        self.scroll_area = scroll
        self.card_container = QtWidgets.QWidget()
        self.card_container.setObjectName("CardContainer")
        self.cards_layout = QtWidgets.QVBoxLayout(self.card_container)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(10)

        self._branches: dict[str, CollapsibleBranch] = {
            "pinned": CollapsibleBranch(
                "pinned", "Pinned Devices", expanded=True, parent=self.card_container
            ),
            "managed": CollapsibleBranch(
                "managed", "Managed Devices (Agent)", expanded=True, parent=self.card_container
            ),
            "identified": CollapsibleBranch(
                "identified", "Identified Devices", expanded=False, parent=self.card_container
            ),
            "unidentified": CollapsibleBranch(
                "unidentified",
                "Unidentified Devices (No Services)",
                expanded=False,
                parent=self.card_container,
            ),
        }
        for key in ("pinned", "managed", "identified", "unidentified"):
            self.cards_layout.addWidget(self._branches[key])

        self._empty_label = QtWidgets.QLabel(
            "No matching devices. Click 'Scan LAN' or '+ Add Device'."
        )
        self._empty_label.setStyleSheet("color: #64748b; padding: 32px;")
        self._empty_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignCenter
            if hasattr(QtCore.Qt, "AlignmentFlag")
            else QtCore.Qt.AlignCenter
        )
        self._empty_label.setVisible(False)
        self.cards_layout.addWidget(self._empty_label)

        self.cards_layout.addStretch(1)
        scroll.setWidget(self.card_container)
        layout.addWidget(scroll, 1)

        self.status_bar = self.statusBar()
        self.status_bar.showMessage(f"{APP_NAME} v{VERSION} ready")

    def _set_filter(self, key: str) -> None:
        self._filter = key
        for k, btn in self._filter_btns.items():
            btn.setChecked(k == key)
        self.refresh_peers()

    def _matches_filter(self, peer: dict[str, Any]) -> bool:
        if self._filter == "hidden":
            return bool(peer.get("hidden", False))
        if peer.get("hidden", False):
            return False
        if self._filter == "all":
            return True
        st = str(peer.get("state") or "")
        if self._filter == "awake":
            return st in ("awake", "sleeping_soon", "waking", "rebooting")
        if self._filter == "asleep":
            return st in ("asleep", "hibernating")
        return st == self._filter

    def refresh_peers(self) -> None:
        summary = self.monitor.get_summary()
        self._filter_btns["all"].setText(f"All ({summary['total']})")
        awake_group = (
            summary["awake"]
            + summary["sleeping_soon"]
            + summary["waking"]
            + summary["rebooting"]
        )
        self._filter_btns["awake"].setText(f"Awake ({awake_group})")
        self._filter_btns["asleep"].setText(
            f"Asleep ({summary['asleep'] + summary['hibernating']})"
        )
        self._filter_btns["off"].setText(f"Off ({summary['off']})")
        self._filter_btns["offline"].setText(f"Offline ({summary['offline']})")
        hidden_cnt = summary.get("hidden", 0)
        self._filter_btns["hidden"].setText(f"Hidden ({hidden_cnt})")
        self._filter_btns["hidden"].setVisible(hidden_cnt > 0 or self._filter == "hidden")

        if self.monitor.effective_secret():
            self.secret_badge.setText("🔒 Paired secret active")
            self.secret_badge.setStyleSheet("color: #22c55e; font-size: 8.5pt;")
        else:
            self.secret_badge.setText("⚠ No pairing secret (Settings → Pairing)")
            self.secret_badge.setStyleSheet("color: #f59e0b; font-size: 8.5pt;")

        peers = [
            p
            for p in self.monitor.list_peers(include_hidden=(self._filter == "hidden"))
            if self._matches_filter(p)
        ]
        delay = self.monitor.config.sleep_delay_sec
        vbar = self.scroll_area.verticalScrollBar()
        saved_scroll = vbar.value()

        branch_keys = ("pinned", "managed", "identified", "unidentified")
        awake_states = ("awake", "sleeping_soon", "waking", "rebooting")
        buckets: dict[str, list[str]] = {k: [] for k in branch_keys}
        awake_counts: dict[str, int] = {k: 0 for k in branch_keys}
        seen_ids: set[str] = set()
        for peer in peers:
            pid = str(peer["id"])
            seen_ids.add(pid)
            group = str(peer.get("device_group") or "")
            if group not in buckets:
                if peer.get("pinned"):
                    group = "pinned"
                else:
                    group = "managed" if peer.get("managed") else "unidentified"
            buckets[group].append(pid)
            if str(peer.get("state") or "") in awake_states:
                awake_counts[group] += 1

            card = self._cards.get(pid)
            if card is None:
                card = PeerCard(peer, sleep_delay_sec=delay, parent=self._branches[group].body)
                card.wake_requested.connect(self._on_wake)
                card.sleep_requested.connect(self._on_sleep)
                card.cancel_requested.connect(self._on_cancel_sleep)
                card.reboot_requested.connect(self._on_reboot)
                card.shutdown_requested.connect(self._on_shutdown)
                card.launch_requested.connect(self._on_launch)
                card.edit_requested.connect(self._on_edit_peer)
                card.identify_requested.connect(self._on_identify_peer)
                card.details_requested.connect(self._on_details_peer)
                card.pin_toggled.connect(self._on_toggle_pin)
                self._cards[pid] = card
            else:
                card.update_peer(peer, sleep_delay_sec=delay)

        stale_ids = [k for k in self._cards if k not in seen_ids]
        structural = bool(stale_ids)
        for key in branch_keys:
            branch = self._branches[key]
            target_visible = len(buckets[key]) > 0 or (
                key == "managed" and self._filter == "all" and bool(peers)
            )
            if branch.card_ids != buckets[key] or branch.isVisible() != target_visible:
                structural = True

        if structural:
            self.card_container.setUpdatesEnabled(False)
        try:
            for stale_id in stale_ids:
                old = self._cards.pop(stale_id)
                old.hide()
                old.setParent(None)
                old.deleteLater()

            for key in branch_keys:
                branch = self._branches[key]
                branch.set_counts(len(buckets[key]), awake_counts[key])
                branch.sync_cards(buckets[key], self._cards)
                target_visible = len(buckets[key]) > 0 or (
                    key == "managed" and self._filter == "all" and bool(peers)
                )
                branch.setVisible(target_visible)

            self._empty_label.setVisible(not peers)
        finally:
            if structural:
                self.card_container.setUpdatesEnabled(True)

        if saved_scroll > 0:
            vbar.setValue(min(saved_scroll, vbar.maximum()))
            if structural:
                QtCore.QTimer.singleShot(
                    0,
                    lambda pos=saved_scroll: self.scroll_area.verticalScrollBar().setValue(
                        min(pos, self.scroll_area.verticalScrollBar().maximum())
                    ),
                )
        if self.tray is not None:
            self.tray.refresh()

    def _tick_countdowns(self) -> None:
        any_soon = False
        for card in self._cards.values():
            if str(card.peer.get("state")) == "sleeping_soon":
                card.refresh_countdown()
                any_soon = True
        if any_soon and self.tray is not None:
            self.tray.refresh()

    def _on_state_transition(self, peer: PeerRecord, old_s: str, new_s: str) -> None:
        if self.tray is not None:
            self.tray.notify_transition(peer, old_s, new_s)
        if self._event_log_dialog is not None and self._event_log_dialog.isVisible():
            self._event_log_dialog.refresh()
        if peer.is_self and new_s == "sleeping_soon":
            self.status_bar.showMessage(
                "Remote sleep requested on this PC — click Cancel Sleep to abort!"
            )

    def _on_wake(self, peer_id: str) -> None:
        res = self.monitor.wake_peer(peer_id)
        if res.get("ok"):
            self.status_bar.showMessage(f"Sent WoL magic packet to {res.get('peer')} ({res.get('mac')})")
        else:
            self.status_bar.showMessage(f"Wake failed: {res.get('error')}")

    def _on_sleep(self, peer_id: str) -> None:
        def worker() -> None:
            res = self.monitor.sleep_peer(peer_id)
            msg = (
                f"Sleep scheduled ({res.get('delay_sec', 0)}s delay — Cancel available)"
                if res.get("ok")
                else f"Sleep failed: {res.get('error')}"
            )
            self.bridge.status_message.emit(msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_cancel_sleep(self, peer_id: str) -> None:
        def worker() -> None:
            res = self.monitor.cancel_peer_power(peer_id)
            msg = "Sleep cancelled." if res.get("ok") else f"Cancel failed: {res.get('error')}"
            self.bridge.status_message.emit(msg)

        threading.Thread(target=worker, daemon=True).start()

    def _confirm_destructive(self, action_label: str, peer_id: str) -> bool:
        peer = self.monitor.get_peer(peer_id)
        name = peer["display_name"] if peer else peer_id
        yes = (
            QtWidgets.QMessageBox.StandardButton.Yes
            if hasattr(QtWidgets.QMessageBox, "StandardButton")
            else QtWidgets.QMessageBox.Yes
        )
        no = (
            QtWidgets.QMessageBox.StandardButton.No
            if hasattr(QtWidgets.QMessageBox, "StandardButton")
            else QtWidgets.QMessageBox.No
        )
        ans = QtWidgets.QMessageBox.question(
            self,
            f"Confirm {action_label}",
            f"Are you sure you want to {action_label.lower()} '{name}'?",
            yes | no,
            no,
        )
        return ans == yes

    def _on_reboot(self, peer_id: str) -> None:
        if self.monitor.config.confirm_reboot and not self._confirm_destructive("Reboot", peer_id):
            return
        res = self.monitor.reboot_peer(peer_id)
        self.status_bar.showMessage("Reboot sent." if res.get("ok") else f"Reboot failed: {res.get('error')}")

    def _on_shutdown(self, peer_id: str) -> None:
        if self.monitor.config.confirm_shutdown and not self._confirm_destructive("Shutdown", peer_id):
            return
        res = self.monitor.shutdown_peer(peer_id)
        self.status_bar.showMessage("Shutdown sent." if res.get("ok") else f"Shutdown failed: {res.get('error')}")

    def _on_launch(self, peer_id: str, action: str) -> None:
        peer = self.monitor.get_peer(peer_id)
        if peer is None:
            return
        ok, msg = launch_action(action, peer, self.monitor.config)
        self.status_bar.showMessage(msg if ok else f"Launch failed: {msg}")

    def _on_edit_peer(self, peer_id: str) -> None:
        peer = self.monitor.get_peer(peer_id)
        if peer is None:
            return
        dlg = PeerEditDialog(peer, self)
        if exec_dialog(dlg):
            if dlg.delete_requested:
                self.monitor.remove_peer(peer_id)
                self.status_bar.showMessage(f"Removed {peer['display_name']}")
                return
            try:
                self.monitor.update_peer(peer_id, dlg.values())
                self.status_bar.showMessage(f"Updated {peer['display_name']}")
            except ValueError as exc:
                QtWidgets.QMessageBox.warning(self, APP_NAME, str(exc))

    def add_device(self) -> None:
        dlg = PeerEditDialog(None, self)
        if exec_dialog(dlg):
            vals = dlg.values()
            if not vals["ip"] and not vals["mac"]:
                QtWidgets.QMessageBox.warning(self, APP_NAME, "Enter at least an IP or MAC address.")
                return
            try:
                self.monitor.add_manual_peer(**{k: v for k, v in vals.items()})
                self.status_bar.showMessage(f"Added device {vals['alias'] or vals['name'] or vals['ip']}")
            except ValueError as exc:
                QtWidgets.QMessageBox.warning(self, APP_NAME, str(exc))

    def _on_identify_peer(self, peer_id: str) -> None:
        self.status_bar.showMessage("Identifying device…")

        def worker() -> None:
            res = self.monitor.identify_peer(peer_id)
            if res.get("ok") and res.get("peer"):
                p = res["peer"]
                msg = (
                    f"Identified {p['display_name']}: "
                    f"{p.get('device_type') or 'Unknown'}"
                    + (f" ({p['vendor']})" if p.get("vendor") else "")
                )
            else:
                msg = f"Identify failed: {res.get('error')}"
            self.bridge.status_message.emit(msg)

        threading.Thread(target=worker, daemon=True, name="lanpulse-identify").start()

    def _on_toggle_pin(self, peer_id: str, pinned: bool) -> None:
        if self.monitor.set_peer_pinned(peer_id, pinned):
            peer = self.monitor.get_peer(peer_id)
            name = peer["display_name"] if peer else peer_id
            self.status_bar.showMessage(
                f"Pinned {name} to top section." if pinned else f"Unpinned {name}."
            )

    def _on_details_peer(self, peer_id: str) -> None:
        peer = self.monitor.get_peer(peer_id)
        if peer is None:
            return
        dlg = DeviceDetailsDialog(peer, self.monitor, self)
        exec_dialog(dlg)
        self.refresh_peers()

    def identify_all_unknown(self) -> None:
        self.identify_all_btn.setEnabled(False)
        self.status_bar.showMessage("Identifying unmanaged LAN devices…")

        def worker() -> None:
            res = self.monitor.identify_unmanaged_peers()
            msg = f"Identified {res.get('identified', 0)} unmanaged device(s)."
            self.bridge.scan_done.emit(msg)

        threading.Thread(target=worker, daemon=True, name="lanpulse-identify-all").start()

    def scan_network(self) -> None:
        self.scan_btn.setEnabled(False)
        self.status_bar.showMessage("Scanning local network…")

        def worker() -> None:
            res = self.monitor.trigger_discovery(sweep_subnet=True)
            msg = f"Scan complete — {res.get('imported_arp', 0)} new device(s) imported"
            self.bridge.scan_done.emit(msg)

        threading.Thread(target=worker, daemon=True).start()

    @Slot(str)
    def _on_scan_done(self, msg: str) -> None:
        self.scan_btn.setEnabled(True)
        self.identify_all_btn.setEnabled(True)
        self.status_bar.showMessage(msg)
        self.refresh_peers()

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

    def _schedule_panel_cleanup_once(self) -> None:
        threading.Thread(
            target=lambda: cleanup_panel_widgets_once(wait_sec=4.0),
            daemon=True,
            name="lanpulse-panel-cleanup",
        ).start()

    def open_event_log(self) -> None:
        if self._event_log_dialog is None:
            self._event_log_dialog = EventLogDialog(self.monitor.event_log, self)
        self._event_log_dialog.refresh()
        self._event_log_dialog.show()
        self._event_log_dialog.raise_()
        self._event_log_dialog.activateWindow()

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
                self.monitor.reload_config(new_cfg)
                if new_cfg.check_updates_enabled:
                    self._update_timer.start(int(new_cfg.update_check_interval_hours) * 3600 * 1000)
                else:
                    self._update_timer.stop()
                self.refresh_peers()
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
