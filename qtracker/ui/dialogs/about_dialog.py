"""About dialog with version, build/runtime info, logs and license/user-guide access."""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker import app_paths
from qtracker.build_info import get_build_info, version_line


class AboutDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("关于 QTracker"))
        info = get_build_info()
        layout = QVBoxLayout(self)
        self.version_label = QLabel(self.tr("QTracker {version}").format(version=info["version"]), self)
        self.version_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(self.version_label)
        self.build_info_label = QLabel(version_line(), self)
        self.build_info_label.setWordWrap(True)
        layout.addWidget(self.build_info_label)
        form = QFormLayout()
        self.qt_version_label = QLabel(f"{info['qt_version']} / PySide6 {info['pyside6_version']}", self)
        self.python_version_label = QLabel(info["python_version"], self)
        ffmpeg = info.get("ffmpeg_versions") or {}
        ffmpeg_text = ", ".join(f"{k} {v}" for k, v in list(ffmpeg.items())[:6]) or "unknown"
        self.ffmpeg_label = QLabel(f"PyAV {info['av_version']} / FFmpeg: {ffmpeg_text}", self)
        self.ffmpeg_label.setWordWrap(True)
        self.build_time_label = QLabel(f"{info['build_time']} ({info['build_channel']})", self)
        form.addRow("Qt / PySide6", self.qt_version_label)
        form.addRow("Python", self.python_version_label)
        form.addRow("PyAV / FFmpeg", self.ffmpeg_label)
        form.addRow(self.tr("构建时间"), self.build_time_label)
        layout.addLayout(form)
        layout.addStretch(1)
        self.open_log_button = QPushButton(self.tr("打开日志目录"), self)
        self.open_log_button.clicked.connect(self._open_logs)
        self.user_guide_button = QPushButton(self.tr("用户指南"), self)
        self.user_guide_button.clicked.connect(self._open_user_guide)
        self.third_party_button = QPushButton(self.tr("第三方许可与声明"), self)
        self.third_party_button.clicked.connect(self._open_third_party)
        action_buttons = (
            self.open_log_button,
            self.user_guide_button,
            self.third_party_button,
        )
        hint_width = max(button.sizeHint().width() for button in action_buttons)
        button_width = max(96, min(hint_width + 8, 140))
        for button in action_buttons:
            button.setFixedWidth(button_width)
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        for button in action_buttons:
            button_row.addWidget(button)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.setContentsMargins(16, 12, 16, 12)
        dialog_width = max(440, button_width * 3 + 8 * 2 + 32)
        self.setFixedSize(dialog_width, 300)

    def _open_path(self, path) -> None:
        if path is None:
            return
        with contextlib.suppress(OSError):
            if path.suffix == "":
                path.parent.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_logs(self) -> None:
        directory = app_paths.logs_dir()
        with contextlib.suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def _open_user_guide(self) -> None:
        self._open_path(app_paths.user_guide_path())

    def _open_third_party(self) -> None:
        self._open_path(app_paths.third_party_notices_path())
