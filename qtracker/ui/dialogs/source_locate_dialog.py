"""Dialog shown when a project's source video is missing or mismatched."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.project import LoadedProject, SourceStatus


class SourceLocateDialog(QDialog):
    def __init__(self, loaded: LoadedProject, parent: QWidget | None = None):
        super().__init__(parent)
        self.loaded = loaded
        self.action = "cancel"
        self.selected_path: Path | None = None
        self.setWindowTitle(self.tr("定位源视频"))
        layout = QVBoxLayout(self)
        source = loaded.manifest.source if hasattr(loaded, "manifest") else None
        filename = getattr(getattr(source, "filename", ""), "strip", lambda: "")() or self.tr("(未记录文件名)")
        meta = loaded.data.source_meta
        if loaded.source_status == SourceStatus.MISMATCH:
            message = self.tr(
                "原路径上的文件内容与项目记录不一致（文件：{name}）。\n期望视频：{w}×{h}，帧率 {fps}。"
            ).format(name=filename, w=meta.width, h=meta.height, fps=float(meta.fps))
        else:
            message = self.tr(
                "找不到项目引用的源视频文件：{name}\n期望视频：{w}×{h}，帧率 {fps}。"
            ).format(name=filename, w=meta.width, h=meta.height, fps=float(meta.fps))
        label = QLabel(message, self)
        label.setWordWrap(True)
        layout.addWidget(label)
        self.detail_label = QLabel(loaded.source_message, self)
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)
        row = QHBoxLayout()
        self.locate_button = QPushButton(self.tr("重新定位视频…"), self)
        self.readonly_button = QPushButton(self.tr("只读打开项目"), self)
        self.cancel_button = QPushButton(self.tr("取消"), self)
        row.addWidget(self.locate_button)
        row.addWidget(self.readonly_button)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)
        self.locate_button.clicked.connect(self._locate)
        self.readonly_button.clicked.connect(self._readonly)
        self.cancel_button.clicked.connect(self._cancel)

    def _locate(self) -> None:
        start = ""
        source = self.loaded.manifest.source if hasattr(self.loaded, "manifest") else None
        if source is not None:
            start = getattr(source, "absolute_path", "") or ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("选择源视频"),
            start,
            self.tr("视频文件 (*.mp4 *.avi *.mov *.mkv *.webm *.flv *.m4v);;所有文件 (*)"),
        )
        if path:
            self.selected_path = Path(path)
            self.action = "relocate"
            self.accept()

    def _readonly(self) -> None:
        self.action = "readonly"
        self.accept()

    def _cancel(self) -> None:
        self.action = "cancel"
        self.reject()

    def result_action(self) -> tuple[str, Path | None]:
        return self.action, self.selected_path
