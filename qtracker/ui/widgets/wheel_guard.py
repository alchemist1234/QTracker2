"""Prevent accidental value changes while scrolling parameter panels with the wheel."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QSlider,
    QWidget,
)

GUARD_CHECKED_PROPERTY = "_qtracker_wheel_guard_installed"


class WheelGuardFilter(QObject):
    """Forward plain wheel events over value editors to the surrounding scroll area.

    Spin boxes, combo boxes and sliders inside a scrollable parameter panel otherwise
    steal wheel events and silently modify values while the user is merely scrolling.
    Holding Ctrl while turning the wheel intentionally adjusts the hovered control.
    """

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() != QEvent.Type.Wheel:
            return super().eventFilter(obj, event)
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        self._forward_wheel(obj, event)
        event.accept()
        return True

    def _forward_wheel(self, widget: QWidget, event) -> bool:
        parent = widget.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is None:
            return False
        angle = event.angleDelta()
        pixel = event.pixelDelta()
        if angle.x() != 0 and angle.y() == 0:
            bar = parent.horizontalScrollBar()
        else:
            bar = parent.verticalScrollBar()
        if pixel.x() or pixel.y():
            delta_px = pixel.y() if pixel.y() else pixel.x()
            if delta_px:
                bar.setValue(bar.value() - int(delta_px))
                return True
        amount = angle.y() if angle.y() != 0 else angle.x()
        if amount == 0:
            return False
        lines = QApplication.wheelScrollLines()
        if lines <= 0:
            lines = 3
        step = max(1, bar.singleStep()) * lines
        bar.setValue(bar.value() - int(round(amount / 120.0 * step)))
        return True


def install_wheel_guard(root: QWidget) -> WheelGuardFilter:
    """Install wheel guard on all spin boxes, combo boxes and sliders under ``root``."""
    guard = WheelGuardFilter(root)
    targets = root.findChildren(QAbstractSpinBox)
    targets += root.findChildren(QComboBox)
    targets += root.findChildren(QSlider)
    for widget in targets:
        if widget.property(GUARD_CHECKED_PROPERTY):
            continue
        widget.setProperty(GUARD_CHECKED_PROPERTY, True)
        widget.installEventFilter(guard)
    return guard
