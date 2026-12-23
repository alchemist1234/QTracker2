"""Message history panel used inside the unified bottom tool window."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class MessagePanel(QWidget):
    """Timestamped history of toast notifications and status messages."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("message_panel")
        self._messages: list[tuple[str, str, str]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.count_label = QLabel(self.tr("共 0 条消息"), self)
        self.clear_button = QPushButton(self.tr("清空消息"), self)
        top.addWidget(self.count_label)
        top.addStretch(1)
        top.addWidget(self.clear_button)
        layout.addLayout(top)
        self.list_widget = QListWidget(self)
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list_widget.setWordWrap(True)
        self.list_widget.setAlternatingRowColors(True)
        layout.addWidget(self.list_widget, 1)
        self.clear_button.clicked.connect(self.clear)

    def add_message(self, level: str, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        level = str(level or "info")
        labels = {
            "success": self.tr("成功"),
            "error": self.tr("错误"),
            "warning": self.tr("警告"),
            "info": self.tr("信息"),
        }
        level_label = labels.get(level, labels["info"])
        text = f"[{timestamp}] [{level_label}] {message}"
        item = QListWidgetItem(text)
        item.setToolTip(text)
        colors = {
            "success": "#2da44e",
            "error": "#d1242f",
            "warning": "#c98a00",
        }
        if level in colors:
            item.setForeground(QColor(colors[level]))
        else:
            item.setForeground(self.palette().color(QPalette.ColorRole.Text))
        self.list_widget.addItem(item)
        self.list_widget.scrollToBottom()
        self._messages.append((timestamp, level, str(message)))
        self.count_label.setText(self.tr("共 {n} 条消息").format(n=len(self._messages)))

    def messages(self) -> list[tuple[str, str, str]]:
        return list(self._messages)

    def clear(self) -> None:
        self.list_widget.clear()
        self._messages.clear()
        self.count_label.setText(self.tr("共 0 条消息"))
