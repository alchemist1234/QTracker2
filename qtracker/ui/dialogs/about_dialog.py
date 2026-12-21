"""About dialog with version and log directory access."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout, QWidget

from qtracker import __version__
from qtracker import app_paths


class AboutDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("关于 QTracker"))
        layout = QVBoxLayout(self)
        self.version_label = QLabel(self.tr("QTracker {version}").format(version=__version__), self)
        layout.addWidget(self.version_label)
        self.log_dir_label = QLabel(str(app_paths.logs_dir()), self)
        self.log_dir_label.setWordWrap(True)
        layout.addWidget(QLabel(self.tr("日志目录："), self))
        layout.addWidget(self.log_dir_label)
        self.open_log_button = QPushButton(self.tr("打开日志目录"), self)
        self.open_log_button.clicked.connect(self._open_logs)
        layout.addWidget(self.open_log_button)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _open_logs(self) -> None:
        directory = app_paths.logs_dir()
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))
