"""Stacked non-modal toast notifications."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class ToastWidget(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._toasts: list[tuple[QFrame, QTimer]] = []
        self.setMaximumWidth(440)

    def active_messages(self) -> list[str]:
        messages = []
        for frame, _timer in self._toasts:
            label = frame.findChild(QLabel, "toast_label")
            if label is not None:
                messages.append(label.text())
        return messages

    def show_toast(self, level: str, message: str, timeout_ms: int = 5000) -> QFrame:
        while len(self._toasts) >= 3:
            frame, timer = self._toasts.pop(0)
            timer.stop()
            frame.deleteLater()
        frame = QFrame(self)
        frame.setObjectName("toast_frame")
        colors = {
            "success": ("#1f5f2b", "#d9ffe0"),
            "error": ("#6b2020", "#ffdada"),
            "warning": ("#66501a", "#fff3c4"),
            "info": ("#1f3d5f", "#dcecff"),
        }
        bg, fg = colors.get(level, colors["info"])
        frame.setStyleSheet(
            f"QFrame#toast_frame {{ background: {bg}; border: 1px solid rgba(255,255,255,0.25);"
            f" border-radius: 6px; }} QLabel#toast_label {{ color: {fg}; padding: 6px; }}"
        )
        row = QHBoxLayout(frame)
        row.setContentsMargins(8, 4, 4, 4)
        label = QLabel(str(message), frame)
        label.setObjectName("toast_label")
        label.setWordWrap(True)
        close_btn = QPushButton("×", frame)
        close_btn.setFixedSize(22, 22)
        close_btn.setFlat(True)
        close_btn.clicked.connect(lambda _=False, f=frame: self._remove(f))
        row.addWidget(label, 1)
        row.addWidget(close_btn)
        self._layout.addWidget(frame)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda f=frame: self._remove(f))
        timer.start(max(200, int(timeout_ms)))
        self._toasts.append((frame, timer))
        frame.show()
        self.adjustSize()
        return frame

    def _remove(self, frame: QFrame) -> None:
        for i, (f, timer) in enumerate(list(self._toasts)):
            if f is frame:
                timer.stop()
                timer.deleteLater()
                self._toasts.pop(i)
                break
        frame.deleteLater()
        if not self._toasts:
            self.hide()

    def show_message(self, message: str, level: str = "info", timeout_ms: int = 5000):
        return self.show_toast(level, message, timeout_ms)

    def clear(self) -> None:
        for frame, timer in self._toasts:
            timer.stop()
            timer.deleteLater()
            frame.deleteLater()
        self._toasts.clear()
        self.hide()
