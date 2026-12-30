"""Viewer dialog for LanPulse persistent peer state-transition Activity Log."""

from __future__ import annotations

from typing import Optional

from lanpulse import APP_NAME
from lanpulse.event_log import EventLog
from lanpulse.qt_compat import QtWidgets


class EventLogDialog(QtWidgets.QDialog):
    """Displays recent peer state transitions with a Pinned-only filter."""

    def __init__(
        self,
        event_log: EventLog,
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.event_log = event_log
        self.setWindowTitle(f"{APP_NAME} Activity Log")
        self.resize(680, 420)
        self.setMinimumSize(500, 300)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QDialog { background-color: #0f172a; color: #f8fafc; }"
            "QCheckBox { color: #e2e8f0; }"
            "QPushButton { background-color: #1e293b; color: #e2e8f0; border: 1px solid #334155;"
            "border-radius: 6px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #334155; }"
            "QPlainTextEdit { background-color: #0b1120; color: #cbd5e1;"
            "font-family: monospace; font-size: 8.5pt; border: 1px solid #334155; border-radius: 6px; }"
        )
        root = QtWidgets.QVBoxLayout(self)
        root.setSpacing(10)

        toolbar = QtWidgets.QHBoxLayout()
        self.pinned_only_cb = QtWidgets.QCheckBox("Pinned computers only")
        self.pinned_only_cb.toggled.connect(self.refresh)
        toolbar.addWidget(self.pinned_only_cb)
        toolbar.addStretch(1)

        refresh_btn = QtWidgets.QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        toolbar.addWidget(refresh_btn)

        clear_btn = QtWidgets.QPushButton("Clear Log")
        clear_btn.setStyleSheet(
            "QPushButton { background-color: #1e293b; color: #f87171; border: 1px solid #334155;"
            "border-radius: 6px; padding: 5px 10px; }"
            "QPushButton:hover { background-color: #334155; }"
        )
        clear_btn.clicked.connect(self._on_clear)
        toolbar.addWidget(clear_btn)
        root.addLayout(toolbar)

        self.log_box = QtWidgets.QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("No state transitions logged yet.")
        root.addWidget(self.log_box, 1)

        footer = QtWidgets.QHBoxLayout()
        path_label = QtWidgets.QLabel(str(self.event_log.path))
        path_label.setStyleSheet("color: #64748b; font-size: 8pt;")
        footer.addWidget(path_label, 1)

        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def refresh(self) -> None:
        lines = self.event_log.read_recent(
            limit=300,
            pinned_only=self.pinned_only_cb.isChecked(),
            newest_first=True,
        )
        if lines:
            self.log_box.setPlainText("\n".join(lines))
        else:
            self.log_box.setPlainText("")

    def _on_clear(self) -> None:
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
            "Clear Activity Log",
            "Clear all logged state transitions?",
            yes | no,
            no,
        )
        if ans == yes:
            self.event_log.clear()
            self.refresh()
