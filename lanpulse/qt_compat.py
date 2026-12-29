"""Qt compatibility layer: prefers PySide6, seamlessly falls back to PyQt5."""

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Signal, Slot
    QT_BACKEND = "PySide6"
except ImportError:
    from PyQt5 import QtCore, QtGui, QtWidgets  # type: ignore
    from PyQt5.QtCore import pyqtSignal as Signal, pyqtSlot as Slot  # type: ignore
    QT_BACKEND = "PyQt5"


def exec_dialog(dlg):
    if hasattr(dlg, "exec"):
        return dlg.exec()
    return dlg.exec_()


def exec_app(app):
    if hasattr(app, "exec"):
        return app.exec()
    return app.exec_()


def exec_menu(menu, global_pos):
    if hasattr(menu, "exec"):
        return menu.exec(global_pos)
    return menu.exec_(global_pos)


def make_qaction(text: str, parent=None):
    cls = getattr(QtGui, "QAction", None) or getattr(QtWidgets, "QAction")
    return cls(text, parent)
