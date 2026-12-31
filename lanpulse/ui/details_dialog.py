"""Device identification details, re-scan, web UI, alias edit, and hide dialog."""

from __future__ import annotations

import threading
from typing import Any

from lanpulse.launchers import launch_web
from lanpulse.monitor import LanPulseMonitor
from lanpulse.qt_compat import QtCore, QtWidgets, Signal


class DeviceDetailsDialog(QtWidgets.QDialog):
    """Displays discovered vendor/type/names/ports/banners for a LAN device."""

    _scan_done = Signal(dict)

    def __init__(
        self,
        peer: dict[str, Any],
        monitor: LanPulseMonitor,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.monitor = monitor
        self.peer_id = str(peer.get("id") or "")
        self.peer = peer
        self.setWindowTitle(f"Device Details — {peer.get('display_name') or peer.get('ip')}")
        self.setMinimumWidth(460)

        self._scan_done.connect(self._on_scan_done)
        self._build_ui()
        self._populate(peer)

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        form = QtWidgets.QFormLayout()
        form.setSpacing(7)

        self.alias_edit = QtWidgets.QLineEdit()
        self.alias_edit.setPlaceholderText("Optional friendly name…")
        form.addRow("Display alias:", self.alias_edit)

        self.hostname_val = QtWidgets.QLabel()
        self.type_val = QtWidgets.QLabel()
        self.vendor_val = QtWidgets.QLabel()
        self.ip_val = QtWidgets.QLabel()
        self.mac_val = QtWidgets.QLabel()
        self.netbios_val = QtWidgets.QLabel()
        self.mdns_val = QtWidgets.QLabel()
        self.rdns_val = QtWidgets.QLabel()
        self.ports_val = QtWidgets.QLabel()
        self.ports_val.setWordWrap(True)
        self.web_val = QtWidgets.QLabel()
        self.web_val.setWordWrap(True)
        self.ssh_val = QtWidgets.QLabel()
        self.ssh_val.setWordWrap(True)
        self.updates_val = QtWidgets.QLabel()
        self.updates_val.setWordWrap(True)

        for label, widget in (
            ("Detected name:", self.hostname_val),
            ("Device type:", self.type_val),
            ("Vendor:", self.vendor_val),
            ("IP address:", self.ip_val),
            ("MAC address:", self.mac_val),
            ("NetBIOS name:", self.netbios_val),
            ("mDNS name:", self.mdns_val),
            ("Reverse DNS:", self.rdns_val),
            ("Open ports:", self.ports_val),
            ("Web UI:", self.web_val),
            ("SSH banner:", self.ssh_val),
            ("Pending updates:", self.updates_val),
        ):
            k = QtWidgets.QLabel(label)
            k.setStyleSheet("color: #94a3b8;")
            form.addRow(k, widget)
        root.addLayout(form)

        self.status_label = QtWidgets.QLabel("")
        self.status_label.setStyleSheet("color: #94a3b8; font-size: 8.5pt;")
        root.addWidget(self.status_label)

        action_row = QtWidgets.QHBoxLayout()
        self.rescan_btn = QtWidgets.QPushButton("Re-Scan Device")
        self.rescan_btn.clicked.connect(self._start_rescan)
        action_row.addWidget(self.rescan_btn)

        self.web_btn = QtWidgets.QPushButton("Open Web UI")
        self.web_btn.clicked.connect(self._open_web)
        action_row.addWidget(self.web_btn)

        self.pin_btn = QtWidgets.QPushButton("Pin Device")
        self.pin_btn.clicked.connect(self._toggle_pinned)
        action_row.addWidget(self.pin_btn)

        self.hide_btn = QtWidgets.QPushButton("Hide Device")
        self.hide_btn.clicked.connect(self._toggle_hidden)
        action_row.addWidget(self.hide_btn)

        self.remove_btn = QtWidgets.QPushButton("Remove Device")
        self.remove_btn.setStyleSheet("color: #f87171;")
        self.remove_btn.clicked.connect(self._remove_device)
        action_row.addWidget(self.remove_btn)

        action_row.addStretch(1)
        root.addLayout(action_row)

        bottom = QtWidgets.QHBoxLayout()
        save_btn = QtWidgets.QPushButton("Save Alias")
        save_btn.clicked.connect(self._save_alias)
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.setDefault(True)
        close_btn.clicked.connect(self.accept)
        bottom.addStretch(1)
        bottom.addWidget(save_btn)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    def _populate(self, peer: dict[str, Any]) -> None:
        self.peer = peer
        self.alias_edit.setText(str(peer.get("alias") or ""))
        self.hostname_val.setText(str(peer.get("name") or "—"))
        self.type_val.setText(str(peer.get("device_type") or "Not scanned yet"))
        vendor = str(peer.get("vendor") or "")
        if not vendor and peer.get("randomized_mac"):
            vendor = "Private / Randomized MAC"
        self.vendor_val.setText(vendor or "Unknown")
        self.ip_val.setText(str(peer.get("ip") or "—"))
        mac_text = str(peer.get("mac") or "—")
        if peer.get("randomized_mac"):
            mac_text += "  (private/randomized)"
        self.mac_val.setText(mac_text)
        self.netbios_val.setText(str(peer.get("netbios_name") or "—"))
        self.mdns_val.setText(str(peer.get("mdns_name") or "—"))
        self.rdns_val.setText(str(peer.get("rdns_name") or "—"))

        ports = peer.get("open_ports") or []
        self.ports_val.setText(", ".join(str(p) for p in ports) if ports else "—")

        web_url = str(peer.get("web_url") or "")
        http_title = str(peer.get("http_title") or "")
        http_server = str(peer.get("http_server") or "")
        web_parts = [p for p in (web_url, http_title, http_server) if p]
        self.web_val.setText("  ·  ".join(web_parts) if web_parts else "—")
        self.web_btn.setEnabled(bool(web_url))

        self.ssh_val.setText(str(peer.get("ssh_banner") or "—"))

        upd_cnt = int(peer.get("updates_available") or 0)
        upd_sum = str(peer.get("updates_summary") or "")
        rbt_req = bool(peer.get("reboot_required", False))
        if not peer.get("managed"):
            self.updates_val.setText("— (unmanaged)")
            self.updates_val.setStyleSheet("color: #94a3b8;")
        elif upd_cnt > 0:
            self.updates_val.setText(upd_sum or f"{upd_cnt} pending system update(s)")
            self.updates_val.setStyleSheet("color: #facc15; font-weight: bold;")
        elif rbt_req:
            self.updates_val.setText(upd_sum or "Reboot required to finish applying updates")
            self.updates_val.setStyleSheet("color: #fb923c; font-weight: bold;")
        else:
            self.updates_val.setText("Up to date")
            self.updates_val.setStyleSheet("color: #94a3b8;")

        is_pinned = bool(peer.get("pinned", False))
        self.pin_btn.setText("Unpin Device" if is_pinned else "Pin Device")
        self.pin_btn.setEnabled(not peer.get("is_self", False))

        is_hidden = bool(peer.get("hidden", False))
        self.hide_btn.setText("Unhide Device" if is_hidden else "Hide Device")
        self.hide_btn.setEnabled(not peer.get("is_self", False))
        self.remove_btn.setEnabled(not peer.get("is_self", False))

    def _start_rescan(self) -> None:
        self.rescan_btn.setEnabled(False)
        self.status_label.setText("Scanning hostname, vendor, NetBIOS, mDNS, and ports…")

        def worker() -> None:
            res = self.monitor.identify_peer(self.peer_id)
            self._scan_done.emit(res)

        threading.Thread(target=worker, daemon=True, name="lanpulse-identify-one").start()

    def _on_scan_done(self, res: dict[str, Any]) -> None:
        self.rescan_btn.setEnabled(True)
        if res.get("ok") and res.get("peer"):
            self._populate(res["peer"])
            self.status_label.setText("Identification complete.")
        else:
            self.status_label.setText(f"Scan failed: {res.get('error', 'unknown error')}")

    def _open_web(self) -> None:
        ok, msg = launch_web(self.peer, self.monitor.config)
        self.status_label.setText(msg if ok else f"Could not open Web UI: {msg}")

    def _save_alias(self) -> None:
        updated = self.monitor.update_peer(self.peer_id, {"alias": self.alias_edit.text().strip()})
        if updated:
            self._populate(updated)
            self.setWindowTitle(f"Device Details — {updated.get('display_name') or updated.get('ip')}")
            self.status_label.setText("Saved display alias.")

    def _toggle_pinned(self) -> None:
        new_pinned = not bool(self.peer.get("pinned", False))
        if self.monitor.set_peer_pinned(self.peer_id, new_pinned):
            updated = self.monitor.get_peer(self.peer_id)
            if updated:
                self._populate(updated)
            self.status_label.setText(
                "Device pinned to top Pinned Devices section."
                if new_pinned
                else "Device unpinned."
            )

    def _remove_device(self) -> None:
        if self.peer.get("is_self"):
            return
        name = str(self.peer.get("display_name") or self.peer.get("name") or self.peer_id)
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
            "Remove Device",
            f"Remove '{name}' from LanPulse?",
            yes | no,
            no,
        )
        if ans == yes and self.monitor.remove_peer(self.peer_id):
            self.accept()

    def _toggle_hidden(self) -> None:
        new_hidden = not bool(self.peer.get("hidden", False))
        if self.monitor.set_peer_hidden(self.peer_id, new_hidden):
            updated = self.monitor.get_peer(self.peer_id)
            if updated:
                self._populate(updated)
            self.status_label.setText(
                "Device hidden from main list (view under 'Hidden' filter)."
                if new_hidden
                else "Device restored to main list."
            )
