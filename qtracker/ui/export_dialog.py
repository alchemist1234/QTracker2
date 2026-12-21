"""Minimal video export dialog (v3.3 transition; replaced by wizard in v3.4)."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.errors import ExportError
from qtracker.core.models import FrameRange
from qtracker.core.video.writer import resolve_video_codec

EXPORT_FILTER = (
    "MP4 Video (*.mp4);;MOV Video (*.mov);;AVI Video (*.avi);;WebM Video (*.webm)"
)


class ExportVideoDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        default_output_path: str = "",
        total_frames: int | None = None,
        default_frame_range: FrameRange | None = None,
        crop_available: bool = False,
        source_fps: Fraction | None = None,
        source_path: str | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("导出视频")
        self.setModal(True)
        self._total_frames = int(total_frames) if total_frames and total_frames > 0 else 0
        self._source_fps = source_fps
        self._source_path = source_path
        self._result_frame_range: FrameRange | None = None
        self._accepted_values: dict | None = None

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        path_row = QHBoxLayout()
        self.output_edit = QLineEdit(default_output_path, self)
        self.output_edit.setPlaceholderText("选择导出文件路径（.mp4/.mov/.avi/.webm）")
        self.browse_btn = QPushButton("浏览…", self)
        self.browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.output_edit, 1)
        path_row.addWidget(self.browse_btn)
        form.addRow("输出文件", path_row)

        self.quality_combo = QComboBox(self)
        self.quality_combo.addItem("高", "high")
        self.quality_combo.addItem("中", "medium")
        self.quality_combo.addItem("低", "low")
        form.addRow("质量", self.quality_combo)

        self.overlay_check = QCheckBox("包含粒子/轨迹叠加层", self)
        self.overlay_check.setChecked(True)
        form.addRow("", self.overlay_check)

        self.crop_check = QCheckBox("使用当前裁切框", self)
        self.crop_check.setEnabled(bool(crop_available))
        self.crop_check.setChecked(bool(crop_available))
        form.addRow("", self.crop_check)

        self.scale_spin = QDoubleSpinBox(self)
        self.scale_spin.setRange(0.25, 2.0)
        self.scale_spin.setSingleStep(0.05)
        self.scale_spin.setValue(1.0)
        self.scale_spin.setSuffix(" ×")
        form.addRow("输出缩放", self.scale_spin)

        range_row = QHBoxLayout()
        self.all_frames_radio = QRadioButton("全部帧", self)
        self.range_radio = QRadioButton("帧范围", self)
        self.start_spin = QSpinBox(self)
        self.end_spin = QSpinBox(self)
        max_frame = self._total_frames if self._total_frames > 0 else 999999
        self.start_spin.setRange(1, max_frame)
        self.end_spin.setRange(1, max_frame)
        self.start_spin.setValue(1)
        self.end_spin.setValue(self._total_frames if self._total_frames > 0 else 1)
        range_row.addWidget(self.all_frames_radio)
        range_row.addWidget(self.range_radio)
        range_row.addWidget(QLabel("起始", self))
        range_row.addWidget(self.start_spin)
        range_row.addWidget(QLabel("结束", self))
        range_row.addWidget(self.end_spin)
        range_row.addStretch(1)
        form.addRow("帧范围", range_row)
        self.all_frames_radio.setChecked(True)
        self.range_radio.toggled.connect(self._update_range_widgets)
        if default_frame_range is not None:
            self.range_radio.setChecked(True)
            self.start_spin.setValue(default_frame_range.start + 1)
            self.end_spin.setValue(default_frame_range.end)
        self._update_range_widgets()

        if source_fps is not None:
            lbl = QLabel(
                f"源帧率: {float(source_fps):.4g} fps"
                + (f"，共 {self._total_frames} 帧" if self._total_frames else "")
            )
            layout.addWidget(lbl)

        self.error_label = QLabel("", self)
        self.error_label.setStyleSheet("color: #d33;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("导出")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.buttons = buttons

    def _update_range_widgets(self, *_args) -> None:
        enabled = self.range_radio.isChecked()
        self.start_spin.setEnabled(enabled)
        self.end_spin.setEnabled(enabled)

    def _browse(self) -> None:
        start_dir = self.output_edit.text().strip()
        if not start_dir and self._source_path:
            start_dir = str(Path(self._source_path).with_name(Path(self._source_path).stem + "_export.mp4"))
        path, _ = QFileDialog.getSaveFileName(
            self, "导出视频", start_dir, EXPORT_FILTER
        )
        if path:
            self.output_edit.setText(path)

    def set_output_path(self, path: str) -> None:
        self.output_edit.setText(str(path))

    def selected_frame_range(self) -> FrameRange | None:
        if self.range_radio.isChecked():
            if self._total_frames <= 0:
                return None
            start = int(self.start_spin.value())
            end = int(self.end_spin.value())
            if start < 1 or end > self._total_frames or start > end:
                return None
            return FrameRange(start - 1, end)
        if self._total_frames <= 0:
            return None
        return FrameRange(0, self._total_frames)

    def validate(self) -> bool:
        self.error_label.setText("")
        path_text = self.output_edit.text().strip()
        if not path_text:
            self.error_label.setText("请选择输出文件路径")
            return False
        output_path = Path(path_text)
        try:
            resolve_video_codec(output_path)
        except ExportError as exc:
            self.error_label.setText(str(exc))
            return False
        parent_dir = output_path.parent if str(output_path.parent) else Path(".")
        if not parent_dir.exists() or not parent_dir.is_dir():
            self.error_label.setText(f"输出目录不存在：{parent_dir}")
            return False
        if self.range_radio.isChecked():
            if self._total_frames <= 0:
                self.error_label.setText("尚未加载可导出的视频帧")
                return False
            start = int(self.start_spin.value())
            end = int(self.end_spin.value())
            if start < 1 or end < start or end > self._total_frames:
                self.error_label.setText(
                    f"帧范围无效：请输入 1–{self._total_frames} 且起始 ≤ 结束"
                )
                return False
        elif self._total_frames <= 0:
            self.error_label.setText("尚未加载可导出的视频帧")
            return False
        if self._source_fps is not None and self._source_fps <= 0:
            self.error_label.setText("源视频帧率无效")
            return False
        return True

    def collect_values(self) -> dict | None:
        if not self.validate():
            return None
        frame_range = self.selected_frame_range()
        if frame_range is None:
            self.error_label.setText("帧范围无效")
            return None
        self._result_frame_range = frame_range
        return {
            "output_path": Path(self.output_edit.text().strip()),
            "quality": self.quality_combo.currentData() or "high",
            "render_overlay": bool(self.overlay_check.isChecked()),
            "use_crop": bool(self.crop_check.isChecked() and self.crop_check.isEnabled()),
            "scale": float(self.scale_spin.value()),
            "frame_range": frame_range,
        }

    def _on_accept(self) -> None:
        values = self.collect_values()
        if values is None:
            return
        self._accepted_values = values
        self.accept()

    def values(self) -> dict | None:
        """Return accepted option values (available after accept)."""
        return dict(self._accepted_values) if self._accepted_values else None

    def get_values(self) -> dict | None:
        return self.values()
