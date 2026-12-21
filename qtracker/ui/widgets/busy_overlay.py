"""Simple busy overlay widget."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class BusyOverlay(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        layout = QVBoxLayout(self)
        self.label = QLabel(self.tr("正在处理…"), self)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet("QLabel { color: white; font-size: 14px; }")
        layout.addWidget(self.label)
        self.hide()

    def show_overlay(self, message: str = "") -> None:
        if message:
            self.label.setText(message)
        self.setGeometry(self.parentWidget().rect() if self.parentWidget() else self.rect())
        self.show()
        self.raise_()

    def hide_overlay(self) -> None:
        self.hide()
