"""Stacked non-modal toast notifications with content-fit heights and fade-out."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class ToastWidget(QWidget):
    sig_layout_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._toasts: list[tuple[QFrame, QTimer]] = []
        self._animations: dict[QFrame, QPropertyAnimation] = {}
        self._fading: set[QFrame] = set()
        self.setMaximumWidth(440)

    def _target_width(self) -> int:
        parent = self.parentWidget()
        if parent is not None and parent.width() > 0:
            return max(180, min(440, int(parent.width()) - 20))
        return 440

    def _sync_layout(self) -> None:
        width = self._target_width()
        self.setFixedWidth(width)
        for frame, _timer in self._toasts:
            label = frame.findChild(QLabel, "toast_label")
            close_btn = frame.findChild(QPushButton, "toast_close")
            if label is None:
                continue
            margins = frame.layout().contentsMargins()
            spacing = frame.layout().spacing()
            if spacing < 0:
                spacing = 6
            close_w = close_btn.width() if close_btn is not None else 22
            label_width = max(60, width - margins.left() - margins.right() - close_w - spacing)
            label.setFixedWidth(label_width)
            text_h = label.heightForWidth(label_width)
            if text_h <= 0:
                text_h = (
                    label.fontMetrics()
                    .boundingRect(0, 0, label_width, 10000, Qt.TextFlag.TextWordWrap, label.text())
                    .height()
                )
            frame_h = max(34, int(text_h) + margins.top() + margins.bottom() + 2)
            frame.setFixedHeight(frame_h)
            frame.setFixedWidth(width)
        self._layout.activate()
        total_h = max(0, self._layout.sizeHint().height())
        self.setFixedHeight(total_h)
        self.sig_layout_changed.emit()

    def active_messages(self) -> list[str]:
        messages = []
        for frame, _timer in self._toasts:
            label = frame.findChild(QLabel, "toast_label")
            if label is not None:
                messages.append(label.text())
        return messages

    def show_toast(self, level: str, message: str, timeout_ms: int = 5000) -> QFrame:
        while len(self._toasts) >= 3:
            self._remove(self._toasts[0][0])
        frame = QFrame(self)
        frame.setObjectName("toast_frame")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        colors = {
            "success": ("#1f5f2b", "#d9ffe0"),
            "error": ("#6b2020", "#ffdada"),
            "warning": ("#66501a", "#fff3c4"),
            "info": ("#1f3d5f", "#dcecff"),
        }
        bg, fg = colors.get(level, colors["info"])
        frame.setStyleSheet(
            f"QFrame#toast_frame {{ background: {bg}; border: 1px solid rgba(255,255,255,0.25);"
            f" border-radius: 6px; }} QLabel#toast_label {{ color: {fg}; }}"
        )
        row = QHBoxLayout(frame)
        row.setContentsMargins(10, 5, 4, 5)
        row.setSpacing(6)
        label = QLabel(str(message), frame)
        label.setObjectName("toast_label")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        close_btn = QPushButton("×", frame)
        close_btn.setObjectName("toast_close")
        close_btn.setFixedSize(22, 22)
        close_btn.setFlat(True)
        close_btn.clicked.connect(lambda _=False, f=frame: self._fade_out(f))
        row.addWidget(label, 1)
        row.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._layout.addWidget(frame)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda f=frame: self._fade_out(f))
        timer.start(max(200, int(timeout_ms)))
        self._toasts.append((frame, timer))
        frame.show()
        self._sync_layout()
        return frame

    def _fade_out(self, frame: QFrame) -> None:
        entry = next(((f, t) for f, t in self._toasts if f is frame), None)
        if entry is None or frame in self._fading:
            return
        _frame, timer = entry
        timer.stop()
        self._fading.add(frame)
        effect = QGraphicsOpacityEffect(frame)
        frame.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", frame)
        anim.setDuration(280)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animations[frame] = anim
        anim.finished.connect(lambda f=frame: self._finish_fade(f))
        anim.start()

    def _finish_fade(self, frame: QFrame) -> None:
        self._remove(frame)

    def _remove(self, frame: QFrame, *, emit_signal: bool = True) -> None:
        anim = self._animations.pop(frame, None)
        if anim is not None:
            anim.stop()
            anim.deleteLater()
        self._fading.discard(frame)
        for i, (f, timer) in enumerate(list(self._toasts)):
            if f is frame:
                timer.stop()
                timer.deleteLater()
                self._toasts.pop(i)
                break
        self._layout.removeWidget(frame)
        frame.deleteLater()
        if not self._toasts:
            self.hide()
            self.setFixedHeight(0)
            if emit_signal:
                self.sig_layout_changed.emit()
            return
        self._sync_layout()

    def show_message(self, message: str, level: str = "info", timeout_ms: int = 5000):
        return self.show_toast(level, message, timeout_ms)

    def clear(self) -> None:
        for frame, timer in self._toasts:
            timer.stop()
            timer.deleteLater()
            anim = self._animations.pop(frame, None)
            if anim is not None:
                anim.stop()
                anim.deleteLater()
            self._layout.removeWidget(frame)
            frame.deleteLater()
        self._toasts.clear()
        self._animations.clear()
        self._fading.clear()
        self.hide()
        self.setFixedHeight(0)
