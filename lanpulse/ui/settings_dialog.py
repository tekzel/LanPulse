"""Settings dialog and Add/Edit device dialog for LanPulse."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Optional

from lanpulse import MAX_SLEEP_DELAY_SEC, MIN_SLEEP_DELAY_SEC, VERSION
from lanpulse.config import (
    AppConfig,
    derive_secret_from_password,
    generate_secret,
    load_effective_secret,
    read_secret_file,
)
from lanpulse.netinfo import get_local_host_info
from lanpulse.qt_compat import QtCore, QtWidgets
from typing import Callable


def _autostart_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "autostart" / "org.tekzel.lanpulse.desktop"


def sync_autostart_entry(enabled: bool, repo_dir: Path) -> None:
    target = _autostart_path()
    if not enabled:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    main_py = repo_dir / "main.py"
    target.write_text(
        f"[Desktop Entry]\n"
        f"Type=Application\n"
        f"Name=LanPulse\n"
        f"Comment=Peer-to-peer network status monitor and Wake-on-LAN\n"
        f"Exec=python3 \"{main_py}\" --minimized\n"
        f"Path={repo_dir}\n"
        f"Icon=org.tekzel.lanpulse\n"
        f"Terminal=false\n"
        f"Categories=Network;System;Qt;\n"
        f"X-KDE-autostart-after=panel\n",
        encoding="utf-8",
    )


class SettingsDialog(QtWidgets.QDialog):
    """Tabbed configuration dialog for power delays, pairing secret, notifications, and apps."""

    def __init__(
        self,
        config: AppConfig,
        repo_dir: Path,
        parent: QtWidgets.QWidget | None = None,
        on_check_updates: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("LanPulse Settings")
        self.setMinimumWidth(500)
        self._orig_config = config
        self._repo_dir = repo_dir
        self._on_check_updates = on_check_updates
        self._result_config: Optional[AppConfig] = None
        self._applied_agent_key: str = ""

        self._build_ui()

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        tabs = QtWidgets.QTabWidget()
        root.addWidget(tabs)

        # --- Tab 1: General & Power ---
        gen_tab = QtWidgets.QWidget()
        gen_form = QtWidgets.QFormLayout(gen_tab)
        gen_form.setSpacing(10)

        self.role_combo = QtWidgets.QComboBox()
        self.role_combo.addItem("Server (Monitor & Control LAN)", "server")
        self.role_combo.addItem("Client (This PC Status & Sleep Cancel Only)", "client")
        idx = self.role_combo.findData(self._orig_config.role)
        self.role_combo.setCurrentIndex(max(0, idx))
        self.role_combo.setToolTip("Restart LanPulse after changing role.")
        gen_form.addRow("Mode / role:", self.role_combo)

        self.sleep_delay_spin = QtWidgets.QSpinBox()
        self.sleep_delay_spin.setRange(MIN_SLEEP_DELAY_SEC, MAX_SLEEP_DELAY_SEC)
        self.sleep_delay_spin.setSuffix(" seconds")
        self.sleep_delay_spin.setValue(self._orig_config.sleep_delay_sec)
        self.sleep_delay_spin.setToolTip(
            "Delay before remote Sleep actually suspends the computer (0 = immediate)."
        )
        gen_form.addRow("Sleep delay (cancellable):", self.sleep_delay_spin)

        self.confirm_reboot_cb = QtWidgets.QCheckBox("Require confirmation before Reboot")
        self.confirm_reboot_cb.setChecked(self._orig_config.confirm_reboot)
        gen_form.addRow("", self.confirm_reboot_cb)

        self.confirm_shutdown_cb = QtWidgets.QCheckBox("Require confirmation before Shutdown")
        self.confirm_shutdown_cb.setChecked(self._orig_config.confirm_shutdown)
        gen_form.addRow("", self.confirm_shutdown_cb)

        self.show_self_cb = QtWidgets.QCheckBox("Show this computer in the peer list")
        self.show_self_cb.setChecked(self._orig_config.show_self_in_list)
        gen_form.addRow("", self.show_self_cb)

        self.autostart_cb = QtWidgets.QCheckBox("Start LanPulse minimized on login")
        self.autostart_cb.setChecked(self._orig_config.autostart or _autostart_path().exists())
        gen_form.addRow("", self.autostart_cb)

        self.check_updates_cb = QtWidgets.QCheckBox("Automatically check GitHub for updates")
        self.check_updates_cb.setChecked(self._orig_config.check_updates_enabled)
        gen_form.addRow("", self.check_updates_cb)

        ver_row = QtWidgets.QHBoxLayout()
        ver_label = QtWidgets.QLabel(f"v{VERSION}")
        ver_label.setStyleSheet("color: #94a3b8; font-weight: bold;")
        ver_row.addWidget(ver_label)
        check_now_btn = QtWidgets.QPushButton("Check Now")
        if self._on_check_updates is not None:
            check_now_btn.clicked.connect(self._on_check_updates)
        else:
            check_now_btn.setEnabled(False)
        ver_row.addWidget(check_now_btn)
        ver_row.addStretch(1)
        gen_form.addRow("Current version:", ver_row)

        tabs.addTab(gen_tab, "General & Power")

        # --- Tab 2: Pairing & Security ---
        sec_tab = QtWidgets.QWidget()
        sec_layout = QtWidgets.QVBoxLayout(sec_tab)
        sec_layout.setSpacing(10)

        intro = QtWidgets.QLabel(
            "Enter the same <b>Pairing Password</b> on every PC to automatically derive an identical "
            "256-bit cluster key — no copying or pasting long keys required. "
            "Only the derived key is stored on disk; the plaintext password is never saved."
        )
        intro.setWordWrap(True)
        sec_layout.addWidget(intro)

        pw_group = QtWidgets.QGroupBox("Pair with Password (Recommended)")
        pw_layout = QtWidgets.QVBoxLayout(pw_group)
        pw_row = QtWidgets.QHBoxLayout()
        self.password_edit = QtWidgets.QLineEdit()
        self.password_edit.setEchoMode(
            QtWidgets.QLineEdit.EchoMode.Password
            if hasattr(QtWidgets.QLineEdit, "EchoMode")
            else QtWidgets.QLineEdit.Password
        )
        self.password_edit.setPlaceholderText("Enter a shared pairing password…")
        pw_row.addWidget(self.password_edit, 1)

        self.pw_reveal_btn = QtWidgets.QPushButton("Show")
        self.pw_reveal_btn.setCheckable(True)
        self.pw_reveal_btn.toggled.connect(self._toggle_password_visibility)
        pw_row.addWidget(self.pw_reveal_btn)
        pw_layout.addLayout(pw_row)

        pw_actions = QtWidgets.QHBoxLayout()
        derive_btn = QtWidgets.QPushButton("Derive Key")
        derive_btn.clicked.connect(self._derive_from_password)
        derive_apply_btn = QtWidgets.QPushButton("Derive & Apply to Local Agent…")
        derive_apply_btn.clicked.connect(self._derive_and_apply_to_agent)
        pw_actions.addWidget(derive_btn)
        pw_actions.addWidget(derive_apply_btn)
        pw_actions.addStretch(1)
        pw_layout.addLayout(pw_actions)
        sec_layout.addWidget(pw_group)

        key_group = QtWidgets.QGroupBox("Derived / Raw Cluster Key")
        key_layout = QtWidgets.QVBoxLayout(key_group)
        key_row = QtWidgets.QHBoxLayout()
        self.secret_edit = QtWidgets.QLineEdit()
        self.secret_edit.setEchoMode(
            QtWidgets.QLineEdit.EchoMode.Password
            if hasattr(QtWidgets.QLineEdit, "EchoMode")
            else QtWidgets.QLineEdit.Password
        )
        self.secret_edit.setPlaceholderText("Derived automatically or paste a key…")
        self.secret_edit.setText(load_effective_secret(self._orig_config))
        key_row.addWidget(self.secret_edit, 1)

        self.reveal_btn = QtWidgets.QPushButton("Show")
        self.reveal_btn.setCheckable(True)
        self.reveal_btn.toggled.connect(self._toggle_secret_visibility)
        key_row.addWidget(self.reveal_btn)
        key_layout.addLayout(key_row)

        key_actions = QtWidgets.QHBoxLayout()
        gen_btn = QtWidgets.QPushButton("Generate Random Key")
        gen_btn.clicked.connect(lambda: self.secret_edit.setText(generate_secret()))
        copy_btn = QtWidgets.QPushButton("Copy Key")
        copy_btn.clicked.connect(self._copy_secret)
        apply_agent_btn = QtWidgets.QPushButton("Apply to Local Agent…")
        apply_agent_btn.clicked.connect(self._apply_to_local_agent)
        key_actions.addWidget(gen_btn)
        key_actions.addWidget(copy_btn)
        key_actions.addWidget(apply_agent_btn)
        key_actions.addStretch(1)
        key_layout.addLayout(key_actions)
        sec_layout.addWidget(key_group)

        agent_key = read_secret_file(self._orig_config.secret_file)
        user_key = (self._orig_config.cluster_secret or "").strip()
        if user_key and agent_key and user_key != agent_key:
            self.agent_status_label = QtWidgets.QLabel(
                "⚠ Local agent key differs from tray config — click 'Apply to Local Agent…'"
            )
            self.agent_status_label.setStyleSheet("color: #f59e0b;")
        else:
            self.agent_status_label = QtWidgets.QLabel(
                f"Agent key file: {self._orig_config.secret_file}"
            )
            self.agent_status_label.setStyleSheet("color: #94a3b8;")
        sec_layout.addWidget(self.agent_status_label)
        sec_layout.addStretch(1)
        tabs.addTab(sec_tab, "Pairing & Security")

        # --- Tab 3: Notifications ---
        notif_tab = QtWidgets.QWidget()
        notif_layout = QtWidgets.QVBoxLayout(notif_tab)
        self.notify_enabled_cb = QtWidgets.QCheckBox("Enable desktop notifications")
        self.notify_enabled_cb.setChecked(self._orig_config.notify_enabled)
        self.notify_pinned_only_cb = QtWidgets.QCheckBox(
            "Only notify for pinned computers (all state changes are still logged)"
        )
        self.notify_pinned_only_cb.setChecked(self._orig_config.notify_pinned_only)
        self.notify_awake_cb = QtWidgets.QCheckBox("Notify when a computer wakes up")
        self.notify_awake_cb.setChecked(self._orig_config.notify_on_awake)
        self.notify_asleep_cb = QtWidgets.QCheckBox("Notify when a computer goes to sleep")
        self.notify_asleep_cb.setChecked(self._orig_config.notify_on_asleep)
        self.notify_off_cb = QtWidgets.QCheckBox("Notify when a computer shuts down")
        self.notify_off_cb.setChecked(self._orig_config.notify_on_off)
        self.notify_offline_cb = QtWidgets.QCheckBox("Notify when a computer unexpectedly goes offline")
        self.notify_offline_cb.setChecked(self._orig_config.notify_on_offline)
        self.notify_warn_cb = QtWidgets.QCheckBox("Urgent warning on this PC when remote Sleep countdown starts")
        self.notify_warn_cb.setChecked(self._orig_config.notify_on_sleep_warning)

        self._notify_sub_cbs = (
            self.notify_pinned_only_cb,
            self.notify_awake_cb,
            self.notify_asleep_cb,
            self.notify_off_cb,
            self.notify_offline_cb,
            self.notify_warn_cb,
        )
        self.notify_enabled_cb.toggled.connect(self._sync_notify_checkboxes)
        self._sync_notify_checkboxes(self.notify_enabled_cb.isChecked())

        notif_layout.addWidget(self.notify_enabled_cb)
        for w in self._notify_sub_cbs:
            notif_layout.addWidget(w)
        notif_layout.addStretch(1)
        tabs.addTab(notif_tab, "Notifications")

        # --- Tab 4: Quick Launch & Network ---
        net_tab = QtWidgets.QWidget()
        net_form = QtWidgets.QFormLayout(net_tab)
        net_form.setSpacing(8)

        self.ssh_user_edit = QtWidgets.QLineEdit(self._orig_config.default_ssh_user)
        self.ssh_user_edit.setPlaceholderText("(optional default username)")
        net_form.addRow("Default SSH user:", self.ssh_user_edit)

        self.ssh_args_edit = QtWidgets.QLineEdit(self._orig_config.ssh_extra_args)
        self.ssh_args_edit.setPlaceholderText("e.g. -X")
        self.ssh_args_edit.setToolTip("Extra arguments passed to ssh (default: -X for X11/image paste)")
        net_form.addRow("SSH flags:", self.ssh_args_edit)

        self.term_edit = QtWidgets.QLineEdit(self._orig_config.terminal_cmd)
        self.term_edit.setPlaceholderText("auto (konsole / gnome-terminal / …)")
        net_form.addRow("Terminal command:", self.term_edit)

        self.fm_edit = QtWidgets.QLineEdit(self._orig_config.file_manager_cmd)
        self.fm_edit.setPlaceholderText("auto (dolphin / nemo / nautilus / …)")
        net_form.addRow("File manager:", self.fm_edit)

        self.rdp_edit = QtWidgets.QLineEdit(self._orig_config.rdp_cmd)
        self.rdp_edit.setPlaceholderText("auto (krdc / remmina / …)")
        net_form.addRow("RDP / VNC client:", self.rdp_edit)

        self.remmina_depth_combo = QtWidgets.QComboBox()
        self.remmina_depth_combo.addItem("GFX RFX Progressive (32 bpp) — Recommended for KDE/Wayland", 63)
        self.remmina_depth_combo.addItem("GFX RFX (32 bpp)", 64)
        self.remmina_depth_combo.addItem("GFX AVC420 (32 bpp)", 65)
        self.remmina_depth_combo.addItem("GFX AVC444 (32 bpp)", 66)
        self.remmina_depth_combo.addItem("Automatic (Remmina default)", 99)
        self.remmina_depth_combo.addItem("True Color (32 bpp, legacy non-GFX)", 32)
        didx = self.remmina_depth_combo.findData(int(self._orig_config.remmina_colordepth))
        self.remmina_depth_combo.setCurrentIndex(max(0, didx))
        net_form.addRow("Remmina RDP mode:", self.remmina_depth_combo)

        self.poll_spin = QtWidgets.QSpinBox()
        self.poll_spin.setRange(5, 300)
        self.poll_spin.setSuffix(" s")
        self.poll_spin.setValue(self._orig_config.poll_interval_sec)
        net_form.addRow("Ping fallback interval:", self.poll_spin)

        local = get_local_host_info(agent_port=self._orig_config.agent_tcp_port)
        wol_text = (
            f"Ready ({local['interface']} · {local['mac']})"
            if local.get("wol_enabled")
            else f"Check BIOS/NIC ({local.get('interface') or 'none'} · {local.get('mac') or 'no MAC'})"
        )
        wol_label = QtWidgets.QLabel(wol_text)
        wol_label.setStyleSheet("color: #22c55e;" if local.get("wol_enabled") else "color: #f59e0b;")
        net_form.addRow("Local WoL status:", wol_label)

        tabs.addTab(net_tab, "Launch & Network")

        # Buttons
        buttons = QtWidgets.QDialogButtonBox(
            (QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
            if hasattr(QtWidgets.QDialogButtonBox, "StandardButton")
            else (QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _sync_notify_checkboxes(self, enabled: bool) -> None:
        for cb in self._notify_sub_cbs:
            cb.setEnabled(bool(enabled))

    def _toggle_password_visibility(self, checked: bool) -> None:
        self.pw_reveal_btn.setText("Hide" if checked else "Show")
        mode = (
            (QtWidgets.QLineEdit.EchoMode.Normal if checked else QtWidgets.QLineEdit.EchoMode.Password)
            if hasattr(QtWidgets.QLineEdit, "EchoMode")
            else (QtWidgets.QLineEdit.Normal if checked else QtWidgets.QLineEdit.Password)
        )
        self.password_edit.setEchoMode(mode)

    def _derive_from_password(self) -> bool:
        pw = self.password_edit.text()
        if not pw.strip():
            QtWidgets.QMessageBox.warning(self, "LanPulse", "Enter a pairing password first.")
            return False
        derived = derive_secret_from_password(pw)
        self.secret_edit.setText(derived)
        self.agent_status_label.setText(
            "Derived 256-bit cluster key from password (click Save or Apply to Local Agent)."
        )
        return True

    def _derive_and_apply_to_agent(self) -> None:
        if not self._derive_from_password():
            return
        self._apply_to_local_agent()

    def _toggle_secret_visibility(self, checked: bool) -> None:
        self.reveal_btn.setText("Hide" if checked else "Show")
        mode = (
            (QtWidgets.QLineEdit.EchoMode.Normal if checked else QtWidgets.QLineEdit.EchoMode.Password)
            if hasattr(QtWidgets.QLineEdit, "EchoMode")
            else (QtWidgets.QLineEdit.Normal if checked else QtWidgets.QLineEdit.Password)
        )
        self.secret_edit.setEchoMode(mode)

    def _copy_secret(self) -> None:
        cb = QtWidgets.QApplication.clipboard()
        if cb is not None:
            cb.setText(self.secret_edit.text().strip())
            self.agent_status_label.setText("Copied secret key to clipboard.")

    def _apply_to_local_agent(self, key_override: Optional[str] = None) -> bool:
        key = (key_override if key_override is not None else self.secret_edit.text()).strip()
        if not key:
            QtWidgets.QMessageBox.warning(self, "LanPulse", "Enter or generate a secret key first.")
            return False
        helper = self._repo_dir / "scripts" / "lanpulse-set-key.sh"
        if not helper.exists():
            QtWidgets.QMessageBox.warning(self, "LanPulse", f"Helper not found: {helper}")
            return False
        try:
            proc = subprocess.run(
                ["pkexec", str(helper), key],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                self._applied_agent_key = key
                self.agent_status_label.setText("Updated local agent key and reloaded service.")
                self.agent_status_label.setStyleSheet("color: #22c55e;")
                return True
            msg = (proc.stderr or proc.stdout or "pkexec cancelled or failed").strip()
            QtWidgets.QMessageBox.warning(self, "LanPulse", f"Failed updating agent key:\n{msg}")
            return False
        except (OSError, subprocess.SubprocessError) as exc:
            QtWidgets.QMessageBox.warning(self, "LanPulse", f"Error launching pkexec:\n{exc}")
            return False

    def _should_offer_agent_sync(self, new_key: str, pw_entered: bool) -> bool:
        if not new_key or new_key == self._applied_agent_key:
            return False
        agent_key = read_secret_file(self._orig_config.secret_file)
        if agent_key == new_key:
            return False
        helper = self._repo_dir / "scripts" / "lanpulse-set-key.sh"
        if not helper.exists():
            return False
        has_local_agent = bool(agent_key) or Path(
            "/etc/systemd/system/lanpulse-agent.service"
        ).exists()
        if not has_local_agent:
            return False
        orig_effective = load_effective_secret(self._orig_config)
        return pw_entered or new_key != orig_effective or bool(agent_key and agent_key != new_key)

    def _on_save(self) -> None:
        cfg = AppConfig.from_dict(self._orig_config.to_dict())
        cfg.role = str(self.role_combo.currentData() or "server")
        cfg.sleep_delay_sec = self.sleep_delay_spin.value()
        cfg.confirm_reboot = self.confirm_reboot_cb.isChecked()
        cfg.confirm_shutdown = self.confirm_shutdown_cb.isChecked()
        cfg.show_self_in_list = self.show_self_cb.isChecked()
        cfg.autostart = self.autostart_cb.isChecked()
        cfg.check_updates_enabled = self.check_updates_cb.isChecked()
        pw_entered = bool(self.password_edit.text().strip())
        if pw_entered:
            cfg.cluster_secret = derive_secret_from_password(self.password_edit.text())
        else:
            cfg.cluster_secret = self.secret_edit.text().strip()
        cfg.notify_enabled = self.notify_enabled_cb.isChecked()
        cfg.notify_pinned_only = self.notify_pinned_only_cb.isChecked()
        cfg.notify_on_awake = self.notify_awake_cb.isChecked()
        cfg.notify_on_asleep = self.notify_asleep_cb.isChecked()
        cfg.notify_on_off = self.notify_off_cb.isChecked()
        cfg.notify_on_offline = self.notify_offline_cb.isChecked()
        cfg.notify_on_sleep_warning = self.notify_warn_cb.isChecked()
        cfg.default_ssh_user = self.ssh_user_edit.text().strip()
        cfg.ssh_extra_args = self.ssh_args_edit.text().strip()
        cfg.terminal_cmd = self.term_edit.text().strip()
        cfg.file_manager_cmd = self.fm_edit.text().strip()
        cfg.rdp_cmd = self.rdp_edit.text().strip()
        cfg.remmina_colordepth = int(self.remmina_depth_combo.currentData() or 63)
        cfg.poll_interval_sec = self.poll_spin.value()
        cfg.clamp()
        cfg.save()
        sync_autostart_entry(cfg.autostart, self._repo_dir)
        if self._should_offer_agent_sync(cfg.cluster_secret, pw_entered):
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
                "Apply Key to Local Agent?",
                "Apply this pairing key to this computer's local lanpulse-agent service as well?\n\n"
                "(Required so other LanPulse PCs see this computer as Paired.)",
                yes | no,
                yes,
            )
            if ans == yes:
                self._apply_to_local_agent(key_override=cfg.cluster_secret)
        self._result_config = cfg
        self.accept()

    def result_config(self) -> Optional[AppConfig]:
        return self._result_config


class PeerEditDialog(QtWidgets.QDialog):
    """Dialog to add an unmanaged LAN device or edit an existing peer."""

    def __init__(
        self,
        peer: Optional[dict[str, Any]] = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.is_edit = peer is not None
        self.setWindowTitle("Edit Device" if self.is_edit else "Add LAN Device")
        self.setMinimumWidth(380)
        self._peer = peer or {}
        self.delete_requested = False

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        form.setSpacing(8)

        self.name_edit = QtWidgets.QLineEdit(str(self._peer.get("name") or ""))
        self.alias_edit = QtWidgets.QLineEdit(str(self._peer.get("alias") or ""))
        self.ip_edit = QtWidgets.QLineEdit(str(self._peer.get("ip") or ""))
        self.mac_edit = QtWidgets.QLineEdit(str(self._peer.get("mac") or ""))
        self.mac_edit.setPlaceholderText("aa:bb:cc:dd:ee:ff")
        self.ssh_user_edit = QtWidgets.QLineEdit(str(self._peer.get("ssh_user") or ""))
        self.share_url_edit = QtWidgets.QLineEdit(str(self._peer.get("share_url") or ""))
        self.share_url_edit.setPlaceholderText("optional, e.g. smb://10.0.0.5/share")
        self.pinned_cb = QtWidgets.QCheckBox("Pin to top of list")
        self.pinned_cb.setChecked(bool(self._peer.get("pinned", False)))
        self.muted_cb = QtWidgets.QCheckBox("Mute notifications for this device")
        self.muted_cb.setChecked(bool(self._peer.get("muted", False)))
        self.hidden_cb = QtWidgets.QCheckBox("Hide device from main list")
        self.hidden_cb.setChecked(bool(self._peer.get("hidden", False)))
        if self._peer.get("is_self"):
            self.hidden_cb.setEnabled(False)

        form.addRow("Hostname:", self.name_edit)
        form.addRow("Display alias:", self.alias_edit)
        form.addRow("IP address:", self.ip_edit)
        form.addRow("MAC address (WoL):", self.mac_edit)
        form.addRow("SSH user:", self.ssh_user_edit)
        form.addRow("Share URL:", self.share_url_edit)
        form.addRow("", self.pinned_cb)
        form.addRow("", self.muted_cb)
        form.addRow("", self.hidden_cb)
        layout.addLayout(form)

        bottom = QtWidgets.QHBoxLayout()
        if self.is_edit and not self._peer.get("is_self"):
            del_btn = QtWidgets.QPushButton("Remove")
            del_btn.setStyleSheet("color: #f87171;")
            del_btn.clicked.connect(self._on_delete)
            bottom.addWidget(del_btn)
        bottom.addStretch(1)

        buttons = QtWidgets.QDialogButtonBox(
            (QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
            if hasattr(QtWidgets.QDialogButtonBox, "StandardButton")
            else (QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

    def _on_delete(self) -> None:
        self.delete_requested = True
        self.accept()

    def values(self) -> dict[str, Any]:
        return {
            "name": self.name_edit.text().strip(),
            "alias": self.alias_edit.text().strip(),
            "ip": self.ip_edit.text().strip(),
            "mac": self.mac_edit.text().strip(),
            "ssh_user": self.ssh_user_edit.text().strip(),
            "share_url": self.share_url_edit.text().strip(),
            "pinned": self.pinned_cb.isChecked(),
            "muted": self.muted_cb.isChecked(),
            "hidden": self.hidden_cb.isChecked(),
        }
