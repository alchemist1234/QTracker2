"""Central shortcut helpers and action construction."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget


def primary_modifier() -> Qt.KeyboardModifier:
    if sys.platform == "darwin":
        return Qt.KeyboardModifier.MetaModifier
    return Qt.KeyboardModifier.ControlModifier


def primary_sequence(key, extra=None) -> QKeySequence:
    sequence = QKeySequence(int(primary_modifier()) | int(key))
    if extra is not None:
        sequence = QKeySequence(int(primary_modifier()) | int(extra) | int(key))
    return sequence


def make_action(
    parent,
    text: str,
    shortcut=None,
    slot=None,
    *,
    tooltip: str = "",
    checkable: bool = False,
    icon=None,
    standard_key=None,
) -> QAction:
    action = QAction(text, parent)
    if standard_key is not None:
        action.setShortcut(QKeySequence(standard_key))
    elif shortcut is not None:
        if isinstance(shortcut, QKeySequence):
            action.setShortcut(shortcut)
        else:
            action.setShortcut(QKeySequence(shortcut))
    action.setCheckable(bool(checkable))
    if tooltip:
        action.setToolTip(tooltip)
        action.setStatusTip(tooltip)
    if icon is not None:
        action.setIcon(icon)
    if slot is not None:
        try:
            action.triggered.connect(slot)
        except Exception:
            pass
    return action


SHORTCUT_TABLE = {
    "open_video": "Ctrl+O",
    "open_project": "Ctrl+Shift+O",
    "save": "Ctrl+S",
    "save_as": "Ctrl+Shift+S",
    "export": "Ctrl+E",
    "undo": "Ctrl+Z",
    "redo": "Ctrl+Y",
    "analyze": "F5",
    "fit": "F",
    "zoom_100": "Ctrl+1",
}
