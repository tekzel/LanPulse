"""Qt update prompt and self-updater progress dialog for LanPulse."""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from lanpulse import APP_NAME
from lanpulse.qt_compat import QtCore, QtGui, QtWidgets, Signal
from lanpulse.updater import UpdateInfo, apply_self_update


class UpdateDialog(QtWidgets.QDialog):
    """Prompts user to update LanPulse from origin/main and runs safe self-update."""

    _log_line = Signal(str)
    _update_done = Signal(bool, str, bool)

    def __init__(
        self,
        info: UpdateInfo,
        repo_dir: Path,
        on_before_restart: Optional[Callable[[], None]] = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.info = info
        self.repo_dir = repo_dir
        self._on_before_restart = on_before_restart
        self.skipped = False
        self._running = False

        self.setWindowTitle(f"{APP_NAME} Update Available")
        self.setMinimumWidth(460)

        self._log_line.connect(self._append_log)
        self._update_done.connect(self._on_finished)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        title = QtWidgets.QLabel(f"{APP_NAME} v{self.info.latest} is available")
        tf = title.font()
        tf.setPointSize(13)
        tf.setBold(True)
        title.setFont(tf)
        layout.addWidget(title)

        desc = QtWidgets.QLabel(
            f"You are currently running <b>v{self.info.current}</b>.<br>"
            "Would you like to pull the latest version from GitHub and restart LanPulse?"
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        link_row = QtWidgets.QHBoxLayout()
        gh_btn = QtWidgets.QPushButton("View on GitHub")
        gh_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(self.info.repo_url))
        )
        link_row.addWidget(gh_btn)
        link_row.addStretch(1)
        layout.addLayout(link_row)

        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMinimumHeight(140)
        self.log_box.setVisible(False)
        self.log_box.setStyleSheet(
            "QPlainTextEdit { background-color: #0b1120; color: #cbd5e1;"
            "font-family: monospace; font-size: 8.5pt; border: 1px solid #334155; border-radius: 6px; }"
        )
        layout.addWidget(self.log_box)

        self.status_label = QtWidgets.QLabel("")
        self.status_label.setStyleSheet("color: #94a3b8;")
        layout.addWidget(self.status_label)

        btn_row = QtWidgets.QHBoxLayout()
        self.skip_btn = QtWidgets.QPushButton("Skip This Version")
        self.skip_btn.clicked.connect(self._on_skip)
        btn_row.addWidget(self.skip_btn)
        btn_row.addStretch(1)

        self.later_btn = QtWidgets.QPushButton("Later")
        self.later_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.later_btn)

        self.update_btn = QtWidgets.QPushButton(f"Update to v{self.info.latest} & Restart")
        self.update_btn.setDefault(True)
        self.update_btn.setStyleSheet(
            "QPushButton { background-color: #2563eb; color: #ffffff; font-weight: bold;"
            "border-radius: 6px; padding: 6px 14px; }"
            "QPushButton:hover { background-color: #3b82f6; }"
            "QPushButton:disabled { background-color: #334155; color: #94a3b8; }"
        )
        self.update_btn.clicked.connect(self._start_update)
        btn_row.addWidget(self.update_btn)
        layout.addLayout(btn_row)

    def _on_skip(self) -> None:
        self.skipped = True
        self.reject()

    def _append_log(self, line: str) -> None:
        self.log_box.appendPlainText(line)

    def _start_update(self) -> None:
        if self._running:
            return
        self._running = True
        self.log_box.setVisible(True)
        self.skip_btn.setEnabled(False)
        self.later_btn.setEnabled(False)
        self.update_btn.setEnabled(False)
        self.status_label.setText(f"Updating to v{self.info.latest}…")
        self._append_log(f"=== Updating {APP_NAME} (v{self.info.current} -> v{self.info.latest}) ===")

        def worker() -> None:
            ok, msg, restart_agent = apply_self_update(
                log_cb=lambda line: self._log_line.emit(line),
                repo_root=str(self.repo_dir),
                refresh_installs=True,
            )
            self._update_done.emit(ok, msg, restart_agent)

        threading.Thread(target=worker, daemon=True, name="lanpulse-self-update").start()

    def _on_finished(self, ok: bool, msg: str, restart_agent: bool) -> None:
        self._running = False
        if not ok:
            self.status_label.setText("Update failed")
            self._append_log(f"[ERROR] {msg}")
            self.skip_btn.setEnabled(True)
            self.later_btn.setEnabled(True)
            self.update_btn.setEnabled(True)
            QtWidgets.QMessageBox.warning(self, "Update Failed", msg)
            return

        self._append_log(f"[OK] {msg}")
        self.status_label.setText(msg)

        if restart_agent:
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
                "Restart System Agent",
                "lanpulse-agent.service is running on this computer.\n\n"
                "Restart it now to apply the update to the background agent?",
                yes | no,
                yes,
            )
            if ans == yes:
                try:
                    subprocess.run(
                        ["pkexec", "systemctl", "restart", "lanpulse-agent.service"],
                        timeout=60,
                    )
                except (OSError, subprocess.SubprocessError):
                    pass

        self._append_log(f"Restarting {APP_NAME}…")
        if self._on_before_restart is not None:
            try:
                self._on_before_restart()
            except Exception:
                pass

        subprocess.Popen(
            [sys.executable, str(self.repo_dir / "main.py"), *sys.argv[1:]],
            cwd=str(self.repo_dir),
            start_new_session=True,
        )
        self.accept()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._running:
            event.ignore()
            return
        super().closeEvent(event)
