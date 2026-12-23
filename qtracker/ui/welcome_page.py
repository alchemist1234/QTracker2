"""Welcome page with recent files, sample video and recovery entries."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker import app_paths


class WelcomePage(QWidget):
    sig_open_video = Signal()
    sig_open_project = Signal()
    sig_open_sample = Signal()
    sig_open_recent = Signal(str, str)  # kind ('project'/'video'), path
    sig_remove_recent = Signal(str, str)
    sig_recover = Signal(str)
    sig_discard_recovery = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        title = QLabel("QTracker", self)
        title.setStyleSheet("font-size: 28px; font-weight: bold;")
        subtitle = QLabel(self.tr("显微镜微纳粒子轨迹分析"), self)
        subtitle.setStyleSheet("color: gray;")
        layout.addWidget(title)
        layout.addWidget(subtitle)
        buttons = QHBoxLayout()
        self.open_video_button = QPushButton(self.tr("打开视频"), self)
        self.open_project_button = QPushButton(self.tr("打开项目"), self)
        self.sample_button = QPushButton(self.tr("示例视频"), self)
        self.sample_button.setEnabled(app_paths.bundled_sample_video() is not None)
        self.sample_button.setToolTip(self.tr("打开内置示例视频（如未打包示例视频则不可用）"))
        for _btn in (self.open_video_button, self.open_project_button, self.sample_button):
            _btn.setAccessibleName(_btn.text())
        for button in (self.open_video_button, self.open_project_button, self.sample_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.open_video_button.clicked.connect(self.sig_open_video)
        self.open_project_button.clicked.connect(self.sig_open_project)
        self.sample_button.clicked.connect(self.sig_open_sample)

        recovery_title = QLabel(self.tr("发现未保存的恢复文件"), self)
        self.recovery_title = recovery_title
        layout.addWidget(recovery_title)
        self.recovery_list = QListWidget(self)
        self.recovery_list.setMaximumHeight(110)
        layout.addWidget(self.recovery_list)
        self.recovery_buttons = QHBoxLayout()
        self.recover_button = QPushButton(self.tr("恢复"), self)
        self.discard_recovery_button = QPushButton(self.tr("丢弃"), self)
        self.recover_button.setAccessibleName(self.tr("恢复"))
        self.discard_recovery_button.setAccessibleName(self.tr("丢弃"))
        self.recovery_buttons.addWidget(self.recover_button)
        self.recovery_buttons.addWidget(self.discard_recovery_button)
        self.recovery_buttons.addStretch(1)
        layout.addLayout(self.recovery_buttons)
        self.recover_button.clicked.connect(self._recover_selected)
        self.discard_recovery_button.clicked.connect(self._discard_selected)
        self.recovery_title.setVisible(False)
        self.recovery_list.setVisible(False)
        self.recover_button.setVisible(False)
        self.discard_recovery_button.setVisible(False)

        recent_title = QLabel(self.tr("最近项目"), self)
        layout.addWidget(recent_title)
        self.recent_list = QListWidget(self)
        layout.addWidget(self.recent_list, 1)
        self.recent_list.itemDoubleClicked.connect(self._on_recent_activated)
        hint = QLabel(self.tr("提示：可将视频或 .qtrk 项目文件拖放到窗口打开"), self)
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)
        self._recoveries = []

    def set_recent_entries(self, projects, videos=()) -> None:
        self.recent_list.clear()
        project_tag = self.tr("[项目]")
        video_tag = self.tr("[视频]")
        for entry in list(projects or []):
            item = QListWidgetItem(f"{project_tag} {entry.name} — {entry.opened_at}")
            item.setData(Qt.ItemDataRole.UserRole, ("project", entry.path))
            item.setToolTip(entry.path)
            self.recent_list.addItem(item)
        for entry in list(videos or []):
            item = QListWidgetItem(f"{video_tag} {entry.name} — {entry.opened_at}")
            item.setData(Qt.ItemDataRole.UserRole, ("video", entry.path))
            item.setToolTip(entry.path)
            self.recent_list.addItem(item)

    def set_recoveries(self, entries) -> None:
        self.recovery_list.clear()
        self._recoveries = list(entries)
        for info in self._recoveries:
            name = info.source_filename or info.path.name
            item = QListWidgetItem(f"{name} — {info.updated_at}")
            item.setData(Qt.ItemDataRole.UserRole, str(info.path))
            self.recovery_list.addItem(item)
        if self._recoveries:
            self.recovery_list.setCurrentRow(0)
        visible = bool(self._recoveries)
        self.recovery_title.setVisible(visible)
        self.recovery_list.setVisible(visible)
        self.recover_button.setVisible(visible)
        self.discard_recovery_button.setVisible(visible)

    def _on_recent_activated(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if data:
            kind, path = data
            self.sig_open_recent.emit(str(kind), str(path))

    def _recover_selected(self) -> None:
        item = self.recovery_list.currentItem()
        if item is not None:
            self.sig_recover.emit(str(item.data(Qt.ItemDataRole.UserRole)))

    def _discard_selected(self) -> None:
        item = self.recovery_list.currentItem()
        if item is not None:
            self.sig_discard_recovery.emit(str(item.data(Qt.ItemDataRole.UserRole)))
