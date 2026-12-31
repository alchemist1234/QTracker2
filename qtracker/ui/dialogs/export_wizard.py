"""Unified export wizard for annotated video and metrics data."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.errors import ExportError
from qtracker.core.io.export import xlsx_available
from qtracker.core.models import FrameRange
from qtracker.core.video.writer import CONTAINER_CONFIG, compute_output_size, resolve_video_codec


class ExportWizard(QDialog):
    sig_export_submitted = Signal(str)

    PAGE_TYPE = 0
    PAGE_VIDEO = 1
    PAGE_DATA = 2
    PAGE_CONFIRM = 3

    def __init__(
        self,
        controller,
        parent: QWidget | None = None,
        *,
        initial_type: str | None = None,
        initial_scope_ids: tuple[int, ...] | None = None,
        filter_ids=None,
    ):
        super().__init__(parent)
        self.controller = controller
        self.setWindowTitle(self.tr("导出向导"))
        self.resize(640, 520)
        self._filter_ids = filter_ids
        if isinstance(initial_scope_ids, bool):
            initial_scope_ids = None
        self._initial_scope_ids = initial_scope_ids
        self._current_type = "video"
        self._last_page = self.PAGE_TYPE
        layout = QVBoxLayout(self)
        self.stack = QStackedWidget(self)
        layout.addWidget(self.stack, 1)

        # Page 0: type selection
        type_page = QWidget(self)
        tl = QVBoxLayout(type_page)
        tl.addWidget(QLabel(self.tr("选择导出内容"), type_page))
        self.video_radio = QRadioButton(self.tr("标注视频（MP4/MOV/AVI/WebM）"), type_page)
        self.csv_radio = QRadioButton(self.tr("数据 CSV"), type_page)
        self.json_radio = QRadioButton(self.tr("数据 JSON"), type_page)
        self.xlsx_radio = QRadioButton(self.tr("数据 XLSX（需要 openpyxl）"), type_page)
        self.type_group = QButtonGroup(self)
        self.type_group.setExclusive(True)
        for radio in (self.video_radio, self.csv_radio, self.json_radio, self.xlsx_radio):
            tl.addWidget(radio)
            self.type_group.addButton(radio)
        self.video_radio.setChecked(True)
        self.xlsx_note_label = QLabel("", type_page)
        self.xlsx_note_label.setStyleSheet("color: #b26a00;")
        tl.addWidget(self.xlsx_note_label)
        if not xlsx_available():
            self.xlsx_radio.setEnabled(False)
            self.xlsx_note_label.setText(self.tr("未安装 openpyxl，XLSX 选项不可用；可安装可选依赖或改用 CSV/JSON"))
        tl.addStretch(1)
        self.stack.addWidget(type_page)
        self.type_page = type_page

        # Page 1: video options
        video_page = QWidget(self)
        vl = QFormLayout(video_page)
        out_row = QHBoxLayout()
        self.video_output_edit = QLineEdit(video_page)
        self.video_browse_button = QPushButton(self.tr("浏览…"), video_page)
        out_row.addWidget(self.video_output_edit, 1)
        out_row.addWidget(self.video_browse_button)
        vl.addRow(self.tr("输出文件"), out_row)
        self.encoder_combo = QComboBox(video_page)
        vl.addRow(self.tr("编码器"), self.encoder_combo)
        self.encoder_note_label = QLabel("", video_page)
        vl.addRow("", self.encoder_note_label)
        fr_row = QHBoxLayout()
        self.frame_all_radio = QRadioButton(self.tr("全部帧"), video_page)
        self.frame_current_radio = QRadioButton(self.tr("当前帧范围"), video_page)
        self.frame_custom_radio = QRadioButton(self.tr("自定义"), video_page)
        self.frame_group = QButtonGroup(self)
        self.frame_group.setExclusive(True)
        for r in (self.frame_all_radio, self.frame_current_radio, self.frame_custom_radio):
            self.frame_group.addButton(r)
            fr_row.addWidget(r)
        self.frame_start_spin = QSpinBox(video_page)
        self.frame_end_spin = QSpinBox(video_page)
        self.frame_start_spin.setRange(1, 1_000_000)
        self.frame_end_spin.setRange(1, 1_000_000)
        fr_row.addWidget(QLabel(self.tr("起"), video_page))
        fr_row.addWidget(self.frame_start_spin)
        fr_row.addWidget(QLabel(self.tr("止"), video_page))
        fr_row.addWidget(self.frame_end_spin)
        vl.addRow(self.tr("帧范围"), fr_row)
        self.crop_check = QCheckBox(self.tr("使用当前导出裁切"), video_page)
        vl.addRow("", self.crop_check)
        self.scale_combo = QComboBox(video_page)
        self.scale_combo.setEditable(True)
        for text in ("100%", "75%", "50%", "25%", "200%"):
            self.scale_combo.addItem(text)
        vl.addRow(self.tr("缩放"), self.scale_combo)
        self.overlay_check = QCheckBox(self.tr("包含叠加层"), video_page)
        vl.addRow("", self.overlay_check)
        self.show_particles_check = QCheckBox(self.tr("粒子"), video_page)
        self.show_marks_check = QCheckBox(self.tr("编号"), video_page)
        self.show_trajectories_check = QCheckBox(self.tr("轨迹"), video_page)
        self.show_frame_label_check = QCheckBox(self.tr("帧号"), video_page)
        self.show_scale_bar_check = QCheckBox(self.tr("比例尺"), video_page)
        overlay_row = QHBoxLayout()
        for cb in (
            self.show_particles_check,
            self.show_marks_check,
            self.show_trajectories_check,
            self.show_frame_label_check,
            self.show_scale_bar_check,
        ):
            overlay_row.addWidget(cb)
        vl.addRow(self.tr("叠加开关"), overlay_row)
        self.quality_combo = QComboBox(video_page)
        self.quality_combo.addItem(self.tr("高"), "high")
        self.quality_combo.addItem(self.tr("中"), "medium")
        self.quality_combo.addItem(self.tr("低"), "low")
        vl.addRow(self.tr("质量"), self.quality_combo)
        self.size_label = QLabel("", video_page)
        vl.addRow(self.tr("输出尺寸"), self.size_label)
        self.stack.addWidget(video_page)
        self.video_page = video_page

        # Page 2: data options
        data_page = QWidget(self)
        dl = QFormLayout(data_page)
        self.scope_all_radio = QRadioButton(self.tr("全部粒子"), data_page)
        self.scope_filter_radio = QRadioButton(self.tr("当前筛选"), data_page)
        self.scope_selection_radio = QRadioButton(self.tr("选中粒子"), data_page)
        self.scope_group = QButtonGroup(self)
        self.scope_group.setExclusive(True)
        for r in (self.scope_all_radio, self.scope_filter_radio, self.scope_selection_radio):
            self.scope_group.addButton(r)
            dl.addRow(r)
        self.scope_all_radio.setChecked(True)
        self.scope_note_label = QLabel("", data_page)
        dl.addRow("", self.scope_note_label)
        data_frame_row = QHBoxLayout()
        self.data_frame_all_radio = QRadioButton(self.tr("全部帧"), data_page)
        self.data_frame_current_radio = QRadioButton(self.tr("当前分析范围"), data_page)
        self.data_frame_custom_radio = QRadioButton(self.tr("自定义"), data_page)
        self.data_frame_group = QButtonGroup(self)
        self.data_frame_group.setExclusive(True)
        for radio in (
            self.data_frame_all_radio,
            self.data_frame_current_radio,
            self.data_frame_custom_radio,
        ):
            self.data_frame_group.addButton(radio)
            data_frame_row.addWidget(radio)
        self.data_frame_start_spin = QSpinBox(data_page)
        self.data_frame_end_spin = QSpinBox(data_page)
        self.data_frame_start_spin.setRange(1, 1_000_000)
        self.data_frame_end_spin.setRange(1, 1_000_000)
        data_frame_row.addWidget(QLabel(self.tr("第"), data_page))
        data_frame_row.addWidget(self.data_frame_start_spin)
        data_frame_row.addWidget(QLabel(self.tr("至"), data_page))
        data_frame_row.addWidget(self.data_frame_end_spin)
        dl.addRow(self.tr("帧范围"), data_frame_row)
        self.data_frame_note_label = QLabel("", data_page)
        self.data_frame_note_label.setWordWrap(True)
        self.data_frame_note_label.setStyleSheet("color: #b26a00;")
        self.data_frame_note_label.setVisible(False)
        dl.addRow("", self.data_frame_note_label)
        self.summary_check = QCheckBox(self.tr("包含汇总"), data_page)
        self.summary_check.setChecked(True)
        dl.addRow("", self.summary_check)
        self.csv_note_label = QLabel(self.tr("CSV 仅包含逐帧明细"), data_page)
        dl.addRow("", self.csv_note_label)
        self.units_note_label = QLabel("", data_page)
        self.units_note_label.setStyleSheet("color: #b26a00;")
        dl.addRow("", self.units_note_label)
        data_out_row = QHBoxLayout()
        self.data_output_edit = QLineEdit(data_page)
        self.data_browse_button = QPushButton(self.tr("浏览…"), data_page)
        data_out_row.addWidget(self.data_output_edit, 1)
        data_out_row.addWidget(self.data_browse_button)
        dl.addRow(self.tr("输出文件"), data_out_row)
        self.stack.addWidget(data_page)
        self.data_page = data_page

        # Page 3: confirm
        confirm_page = QWidget(self)
        cl = QVBoxLayout(confirm_page)
        cl.addWidget(QLabel(self.tr("确认导出信息"), confirm_page))
        self.summary_label = QLabel("", confirm_page)
        self.summary_label.setWordWrap(True)
        cl.addWidget(self.summary_label)
        cl.addStretch(1)
        self.stack.addWidget(confirm_page)
        self.confirm_page = confirm_page

        self.error_label = QLabel("", self)
        self.error_label.setStyleSheet("color: #d33;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        nav = QHBoxLayout()
        self.back_button = QPushButton(self.tr("返回修改"), self)
        self.next_button = QPushButton(self.tr("下一步"), self)
        self.start_button = QPushButton(self.tr("开始导出"), self)
        self.cancel_button = QPushButton(self.tr("取消"), self)
        nav.addWidget(self.cancel_button)
        nav.addStretch(1)
        nav.addWidget(self.back_button)
        nav.addWidget(self.next_button)
        nav.addWidget(self.start_button)
        layout.addLayout(nav)

        self.back_button.clicked.connect(self._go_back)
        self.next_button.clicked.connect(self._go_next)
        self.cancel_button.clicked.connect(self.reject)
        self.start_button.clicked.connect(self.start_export)
        self.video_browse_button.clicked.connect(self._browse_video)
        self.data_browse_button.clicked.connect(self._browse_data)
        self.video_output_edit.textChanged.connect(self._on_video_output_changed)
        self.encoder_combo.currentIndexChanged.connect(self._update_encoder_note)
        self.video_radio.toggled.connect(self._on_type_radio)
        self.csv_radio.toggled.connect(self._on_type_radio)
        self.json_radio.toggled.connect(self._on_type_radio)
        self.xlsx_radio.toggled.connect(self._on_type_radio)
        self.overlay_check.toggled.connect(self._update_overlay_controls)
        self.crop_check.toggled.connect(self._update_size_label)
        self.scale_combo.currentTextChanged.connect(self._update_size_label)
        for cb in (
            self.show_particles_check,
            self.show_marks_check,
            self.show_trajectories_check,
            self.show_frame_label_check,
            self.show_scale_bar_check,
        ):
            cb.toggled.connect(self._update_size_label)
        self.frame_current_radio.toggled.connect(self._update_range_enabled)
        self.frame_custom_radio.toggled.connect(self._update_range_enabled)
        self.data_frame_current_radio.toggled.connect(self._update_data_frame_range_enabled)
        self.data_frame_custom_radio.toggled.connect(self._update_data_frame_range_enabled)
        self.data_frame_start_spin.valueChanged.connect(self._update_data_frame_note)
        self.data_frame_end_spin.valueChanged.connect(self._update_data_frame_note)
        self.summary_check.toggled.connect(self._update_data_notes)

        defaults = getattr(getattr(controller, "app_settings", None), "export_defaults", None)
        self._load_defaults(defaults)
        self._refresh_context()
        if initial_scope_ids is not None:
            self.scope_selection_radio.setChecked(True)
        self._current_type = "video"
        if initial_type:
            self.set_type(initial_type)
        else:
            self.stack.setCurrentIndex(self.PAGE_TYPE)
            self.back_button.setVisible(False)
            self.next_button.setVisible(True)
            self.start_button.setVisible(False)

    # ----- initialization helpers ---------------------------------------
    def _load_defaults(self, defaults) -> None:
        quality = getattr(defaults, "video_quality", "high") if defaults else "high"
        idx = self.quality_combo.findData(quality)
        if idx >= 0:
            self.quality_combo.setCurrentIndex(idx)
        self.overlay_check.setChecked(bool(getattr(defaults, "include_overlay", True)) if defaults else True)
        self.crop_check.setChecked(bool(getattr(defaults, "use_crop", True)) if defaults else True)
        self.summary_check.setChecked(bool(getattr(defaults, "include_summary", True)) if defaults else True)

    def _refresh_context(self) -> None:
        c = self.controller
        doc = getattr(c, "document", None)
        if doc is None:
            return
        meta = doc.data.source_meta
        count = int(meta.frame_count or 1)
        self.frame_start_spin.setRange(1, max(1, count))
        self.frame_end_spin.setRange(1, max(1, count))
        self.frame_start_spin.setValue(1)
        self.frame_end_spin.setValue(max(1, count))
        self.frame_current_radio.setEnabled(doc.data.frame_range is not None)
        if doc.data.frame_range is not None:
            self.frame_current_radio.setText(
                self.tr("当前帧范围（{a}–{b}）").format(a=doc.data.frame_range.start + 1, b=doc.data.frame_range.end)
            )
        self.frame_all_radio.setChecked(True)
        self.data_frame_start_spin.setRange(1, max(1, count))
        self.data_frame_end_spin.setRange(1, max(1, count))
        self.data_frame_start_spin.setValue(1)
        self.data_frame_end_spin.setValue(max(1, count))
        self.data_frame_current_radio.setEnabled(doc.data.frame_range is not None)
        if doc.data.frame_range is not None:
            self.data_frame_current_radio.setText(
                self.tr("当前分析范围（{a}–{b}）").format(a=doc.data.frame_range.start + 1, b=doc.data.frame_range.end)
            )
            self.data_frame_current_radio.setChecked(True)
        else:
            self.data_frame_all_radio.setChecked(True)
        crop_text = (
            self.tr("使用当前导出裁切（{roi}）").format(roi=doc.data.export_roi)
            if doc.data.export_roi
            else self.tr("使用当前导出裁切（无，请在画布用 ROI 工具框选）")
        )
        self.crop_check.setText(crop_text)
        self.crop_check.setEnabled(doc.data.export_roi is not None)
        if doc.data.export_roi is None:
            self.crop_check.setChecked(False)
        display = doc.data.display
        self.show_particles_check.setChecked(display.show_particles)
        self.show_marks_check.setChecked(display.show_marks)
        self.show_trajectories_check.setChecked(display.show_trajectories)
        self.show_frame_label_check.setChecked(display.show_frame_label)
        self.show_scale_bar_check.setChecked(display.show_scale_bar)
        source = Path(doc.data.source_path) if doc.data.source_path else Path("video")
        if not self.video_output_edit.text().strip():
            fmt = (
                getattr(getattr(c.app_settings, "export_defaults", None), "video_format", "mp4")
                if getattr(c, "app_settings", None)
                else "mp4"
            )
            self.video_output_edit.setText(str(source.with_name(source.stem + "_export." + str(fmt))))
        if not self.data_output_edit.text().strip():
            self.data_output_edit.setText(str(source.with_name(source.stem + "_metrics.csv")))
        selection = (
            frozenset(int(i) for i in self._initial_scope_ids)
            if self._initial_scope_ids is not None
            else frozenset(getattr(c, "selection", frozenset()))
        )
        self.scope_selection_radio.setText(self.tr("选中粒子（{n} 条）").format(n=len(selection)))
        self.scope_selection_radio.setEnabled(bool(selection))
        filter_ids = self._filter_ids if self._filter_ids is not None else getattr(c, "filter_ids", None)
        if filter_ids is not None and len(filter_ids) == 0:
            filter_ids = None
        self.scope_filter_radio.setText(
            self.tr("当前筛选（{n} 条）").format(n=len(filter_ids)) if filter_ids else self.tr("当前筛选")
        )
        self.scope_filter_radio.setEnabled(bool(filter_ids))
        calibrated = doc.data.calibration.px_per_um is not None
        self.units_note_label.setText("" if calibrated else self.tr("未设置比例尺，将以 px / px/s 导出"))
        self._update_overlay_controls()
        self._update_range_enabled()
        self._update_data_frame_range_enabled()
        self._update_data_frame_note()
        self._update_encoder_options()
        self._update_size_label()
        self._update_data_notes()

    def _on_video_output_changed(self, _text: str) -> None:
        self._update_encoder_options()
        self._update_size_label()

    def _update_encoder_options(self) -> None:
        ext = Path(self.video_output_edit.text().strip()).suffix.lower()
        current = self.encoder_combo.currentData() or "auto"
        self.encoder_combo.blockSignals(True)
        self.encoder_combo.clear()
        self.encoder_combo.addItem(self.tr("自动（按扩展名）"), "auto")
        config = CONTAINER_CONFIG.get(ext)
        if config:
            for codec in config["fallbacks"]:
                self.encoder_combo.addItem(codec, codec)
        idx = self.encoder_combo.findData(current)
        self.encoder_combo.setCurrentIndex(max(0, idx))
        self.encoder_combo.blockSignals(False)
        self._update_encoder_note()

    def _update_encoder_note(self, *_args) -> None:
        ext = Path(self.video_output_edit.text().strip()).suffix.lower()
        config = CONTAINER_CONFIG.get(ext)
        if not config:
            self.encoder_note_label.setText(self.tr("请选择受支持的扩展名（.mp4/.mov/.avi/.webm）"))
            return
        codec = self.encoder_combo.currentData() or "auto"
        try:
            chosen = resolve_video_codec(Path("x" + ext), codec)
            self.encoder_note_label.setText(f"{chosen[1]} / {chosen[3]}")
        except ExportError as exc:
            self.encoder_note_label.setText(str(exc))

    def _update_overlay_controls(self, *_args) -> None:
        enabled = self.overlay_check.isChecked()
        for cb in (
            self.show_particles_check,
            self.show_marks_check,
            self.show_trajectories_check,
            self.show_frame_label_check,
            self.show_scale_bar_check,
        ):
            cb.setEnabled(enabled)

    def _update_range_enabled(self, *_args) -> None:
        custom = self.frame_custom_radio.isChecked()
        self.frame_start_spin.setEnabled(custom)
        self.frame_end_spin.setEnabled(custom)

    def _update_data_frame_range_enabled(self, *_args) -> None:
        custom = self.data_frame_custom_radio.isChecked()
        self.data_frame_start_spin.setEnabled(custom)
        self.data_frame_end_spin.setEnabled(custom)
        self._update_data_frame_note()

    def _update_data_frame_note(self, *_args) -> None:
        show = False
        doc = getattr(self.controller, "document", None)
        if self.data_frame_custom_radio.isChecked() and doc is not None:
            start = int(self.data_frame_start_spin.value())
            end = int(self.data_frame_end_spin.value())
            count = int(doc.data.source_meta.frame_count or 0)
            if start <= end:
                custom = None if (start == 1 and end == count) else FrameRange(start - 1, end)
                show = custom != doc.data.frame_range
        self.data_frame_note_label.setVisible(show)
        self.data_frame_note_label.setText(
            self.tr("注意：自定义范围与当前分析范围不同，仅过滤已有轨迹结果，不会自动重新分析。") if show else ""
        )

    def _update_data_notes(self, *_args) -> None:
        fmt = self.current_type()
        is_csv = fmt == "csv"
        self.summary_check.setEnabled(not is_csv)
        self.csv_note_label.setVisible(is_csv)

    def _update_size_label(self, *_args) -> None:
        doc = getattr(self.controller, "document", None)
        if doc is None:
            self.size_label.setText("—")
            return
        meta = doc.data.source_meta
        crop = doc.data.export_roi if self.crop_check.isChecked() else None
        try:
            scale = self._parse_scale()
            w, h = compute_output_size(meta.width, meta.height, crop, scale, "yuv420p")
            self.size_label.setText(f"{w} × {h} px" + ("（偶数对齐）" if (w, h) != (meta.width, meta.height) else ""))
        except Exception as exc:
            self.size_label.setText(str(exc))

    def _parse_scale(self) -> float:
        text = self.scale_combo.currentText().strip().rstrip("%")
        value = float(text)
        if value > 4.0:
            value = value / 100.0
        if not (0.05 <= value <= 4.0):
            raise ExportError(self.tr("缩放超出范围 5%–400%"))
        return value

    # ----- navigation ----------------------------------------------------
    def current_type(self) -> str:
        if self.video_radio.isChecked():
            return "video"
        if self.csv_radio.isChecked():
            return "csv"
        if self.json_radio.isChecked():
            return "json"
        return "xlsx"

    def set_type(self, kind: str) -> None:
        kind = str(kind).lower()
        if kind in ("video", "mp4", "mov", "avi", "webm"):
            self.video_radio.setChecked(True)
            self._current_type = "video"
        elif kind == "csv":
            self.csv_radio.setChecked(True)
            self._current_type = "csv"
        elif kind == "json":
            self.json_radio.setChecked(True)
            self._current_type = "json"
        elif kind == "xlsx" and self.xlsx_radio.isEnabled():
            self.xlsx_radio.setChecked(True)
            self._current_type = "xlsx"
        self._goto_options_page()

    def _on_type_radio(self, *_args) -> None:
        self._current_type = self.current_type()
        self.error_label.setText("")

    def _goto_options_page(self) -> None:
        kind = self.current_type()
        self._current_type = kind
        if kind == "video":
            self.stack.setCurrentIndex(self.PAGE_VIDEO)
            self._last_page = self.PAGE_VIDEO
            self._update_encoder_options()
            self._update_size_label()
        else:
            self.stack.setCurrentIndex(self.PAGE_DATA)
            self._last_page = self.PAGE_DATA
            self._update_data_notes()
            self._sync_data_extension()
        self.next_button.setVisible(True)
        self.back_button.setVisible(True)
        self.start_button.setVisible(False)
        self.error_label.setText("")

    def _sync_data_extension(self) -> None:
        kind = self.current_type()
        ext = "." + ("csv" if kind == "csv" else "json" if kind == "json" else "xlsx")
        text = self.data_output_edit.text().strip()
        if text:
            p = Path(text)
            if p.suffix.lower() != ext:
                self.data_output_edit.setText(str(p.with_suffix(ext)))

    def _go_next(self) -> None:
        self.error_label.setText("")
        if self.stack.currentIndex() == self.PAGE_TYPE:
            self._goto_options_page()
            return
        if self.stack.currentIndex() in (self.PAGE_VIDEO, self.PAGE_DATA):
            if not self._validate_options():
                return
            self.summary_label.setText(self.summary_text())
            self.stack.setCurrentIndex(self.PAGE_CONFIRM)
            self.next_button.setVisible(False)
            self.start_button.setVisible(True)
            self.back_button.setVisible(True)

    def _go_back(self) -> None:
        self.error_label.setText("")
        idx = self.stack.currentIndex()
        if idx == self.PAGE_CONFIRM:
            self.stack.setCurrentIndex(self.PAGE_VIDEO if self._current_type == "video" else self.PAGE_DATA)
            self.next_button.setVisible(True)
            self.start_button.setVisible(False)
        elif idx in (self.PAGE_VIDEO, self.PAGE_DATA):
            self.stack.setCurrentIndex(self.PAGE_TYPE)
            self.next_button.setVisible(True)
            self.start_button.setVisible(False)
            self.back_button.setVisible(False)

    def _validate_options(self) -> bool:
        doc = getattr(self.controller, "document", None)
        if doc is None:
            self.error_label.setText(self.tr("没有打开的文档"))
            return False
        if self._current_type == "video":
            if getattr(self.controller, "is_read_only", False):
                self.error_label.setText(self.tr("只读模式下无法导出视频"))
                return False
            path_text = self.video_output_edit.text().strip()
            if not path_text:
                self.error_label.setText(self.tr("请选择输出文件路径"))
                return False
            path = Path(path_text)
            try:
                resolve_video_codec(path, self.encoder_combo.currentData() or "auto")
            except ExportError as exc:
                self.error_label.setText(str(exc))
                return False
            if not path.parent.exists() or not path.parent.is_dir():
                self.error_label.setText(self.tr("输出目录不存在：{p}").format(p=path.parent))
                return False
            count = int(doc.data.source_meta.frame_count or 0)
            if count <= 0:
                self.error_label.setText(self.tr("视频帧信息尚未就绪"))
                return False
            if self.frame_custom_radio.isChecked():
                start = int(self.frame_start_spin.value())
                end = int(self.frame_end_spin.value())
                if start < 1 or end < start or end > count:
                    self.error_label.setText(self.tr("帧范围无效"))
                    return False
            try:
                self._parse_scale()
            except Exception as exc:
                self.error_label.setText(str(exc))
                return False
        else:
            path_text = self.data_output_edit.text().strip()
            if not path_text:
                self.error_label.setText(self.tr("请选择输出文件路径"))
                return False
            ext = ".csv" if self._current_type == "csv" else ".json" if self._current_type == "json" else ".xlsx"
            path = Path(path_text)
            if path.suffix.lower() != ext:
                path = path.with_suffix(ext) if path.suffix else Path(str(path) + ext)
                self.data_output_edit.setText(str(path))
                path_text = str(path)
            if not path.parent.exists() or not path.parent.is_dir():
                self.error_label.setText(self.tr("输出目录不存在：{p}").format(p=path.parent))
                return False
            if self._current_type == "xlsx" and not xlsx_available():
                self.error_label.setText(self.tr("未安装 openpyxl，无法导出 XLSX"))
                return False
            count = int(doc.data.source_meta.frame_count or 0)
            if count <= 0:
                self.error_label.setText(self.tr("视频帧信息尚未就绪"))
                return False
            if self.data_frame_custom_radio.isChecked():
                start = int(self.data_frame_start_spin.value())
                end = int(self.data_frame_end_spin.value())
                if start < 1 or end < start or end > count:
                    self.error_label.setText(self.tr("导出帧范围无效"))
                    return False
        return True

    def _selected_scope_ids(self) -> tuple[int, ...] | None:
        if self.scope_all_radio.isChecked():
            return None
        if self.scope_selection_radio.isChecked():
            if self._initial_scope_ids is not None:
                return tuple(sorted(int(i) for i in self._initial_scope_ids))
            return tuple(sorted(getattr(self.controller, "selection", frozenset())))
        filter_ids = self._filter_ids if self._filter_ids is not None else getattr(self.controller, "filter_ids", None)
        if filter_ids is not None and len(filter_ids) > 0:
            return tuple(sorted(int(i) for i in filter_ids))
        return None

    def video_kwargs(self) -> dict:
        doc = self.controller.document
        count = int(doc.data.source_meta.frame_count or 0)
        if self.frame_custom_radio.isChecked():
            frame_range = FrameRange(int(self.frame_start_spin.value()) - 1, int(self.frame_end_spin.value()))
        elif self.frame_current_radio.isChecked() and doc.data.frame_range is not None:
            frame_range = doc.data.frame_range
        else:
            frame_range = FrameRange(0, count)
        display = doc.data.display.model_copy(
            update={
                "show_particles": self.show_particles_check.isChecked(),
                "show_marks": self.show_marks_check.isChecked(),
                "show_trajectories": self.show_trajectories_check.isChecked(),
                "show_frame_label": self.show_frame_label_check.isChecked(),
                "show_scale_bar": self.show_scale_bar_check.isChecked(),
            }
        )
        return {
            "output_path": Path(self.video_output_edit.text().strip()),
            "frame_range": frame_range,
            "use_export_roi": bool(self.crop_check.isChecked() and self.crop_check.isEnabled()),
            "scale": self._parse_scale(),
            "render_overlay": bool(self.overlay_check.isChecked()),
            "display": display,
            "quality": self.quality_combo.currentData() or "high",
            "video_codec": self.encoder_combo.currentData() or "auto",
        }

    def data_kwargs(self) -> dict:
        fmt = self.current_type()
        is_csv = fmt == "csv"
        doc = self.controller.document
        frame_range: FrameRange | None = None
        if self.data_frame_custom_radio.isChecked():
            frame_range = FrameRange(
                int(self.data_frame_start_spin.value()) - 1,
                int(self.data_frame_end_spin.value()),
            )
        elif self.data_frame_current_radio.isChecked() and doc is not None and doc.data.frame_range is not None:
            frame_range = doc.data.frame_range
        return {
            "scope_ids": self._selected_scope_ids(),
            "fmt": fmt,
            "include_summary": False if is_csv else bool(self.summary_check.isChecked()),
            "output_path": Path(self.data_output_edit.text().strip()),
            "frame_range": frame_range,
        }

    def summary_text(self) -> str:
        doc = self.controller.document
        if doc is None:
            return ""
        if self._current_type == "video":
            kwargs = self.video_kwargs()
            fr = kwargs["frame_range"]
            return self.tr(
                "类型：标注视频\n源文件：{src}\n帧范围：{a}–{b}（共 {n} 帧）\n裁切：{crop}\n缩放：{scale:g}×\n叠加层：{overlay}\n编码器：{codec} / 质量：{quality}\n输出：{out}"
            ).format(
                src=doc.data.source_path,
                a=fr.start + 1,
                b=fr.end,
                n=fr.count,
                crop=str(doc.data.export_roi) if kwargs["use_export_roi"] and doc.data.export_roi else self.tr("无"),
                scale=kwargs["scale"],
                overlay=self.tr("是") if kwargs["render_overlay"] else self.tr("否"),
                codec=kwargs["video_codec"],
                quality=kwargs["quality"],
                out=kwargs["output_path"],
            )
        kwargs = self.data_kwargs()
        ids = kwargs["scope_ids"]
        fr = kwargs.get("frame_range")
        frame_text = (
            self.tr("全部帧")
            if fr is None
            else self.tr("第 {a}–{b} 帧（共 {n} 帧）").format(a=fr.start + 1, b=fr.end, n=fr.count)
        )
        return self.tr("类型：数据 {fmt}\n轨迹范围：{scope}\n帧范围：{frame}\n包含汇总：{summary}\n输出：{out}").format(
            fmt=str(self._current_type).upper(),
            scope=self.tr("全部粒子") if ids is None else self.tr("{n} 条轨迹").format(n=len(ids)),
            frame=frame_text,
            summary=self.tr("是") if kwargs["include_summary"] else self.tr("否"),
            out=kwargs["output_path"],
        )

    def values(self) -> dict:
        if self._current_type == "video":
            return self.video_kwargs()
        return self.data_kwargs()

    def start_export(self) -> bool:
        self.error_label.setText("")
        if not self._validate_options():
            return False
        if self._current_type == "video":
            path = Path(self.video_output_edit.text().strip())
        else:
            path = Path(self.data_output_edit.text().strip())
        if path.exists():
            ret = QMessageBox.question(
                self,
                self.tr("确认覆盖"),
                self.tr("文件已存在，是否覆盖？\n{path}").format(path=path),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                return False
        if self._current_type == "video":
            task_id = self.controller.submit_video_export(**self.video_kwargs())
            kind = "video"
        else:
            kwargs = self.data_kwargs()
            task_id = self.controller.submit_data_export(
                kwargs["scope_ids"],
                kwargs["fmt"],
                kwargs["include_summary"],
                kwargs["output_path"],
                frame_range=kwargs["frame_range"],
            )
            kind = "data"
        if not task_id:
            self.error_label.setText(self.tr("无法启动导出任务（可能有冲突或参数无效），请查看提示"))
            return False
        self.sig_export_submitted.emit(kind)
        self.accept()
        return True

    # ----- browse --------------------------------------------------------
    def _browse_video(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("导出视频"),
            self.video_output_edit.text().strip(),
            self.tr("MP4 视频 (*.mp4);;MOV 视频 (*.mov);;AVI 视频 (*.avi);;WebM 视频 (*.webm)"),
        )
        if path:
            self.video_output_edit.setText(path)

    def _browse_data(self) -> None:
        filters = {
            "csv": self.tr("CSV 文件 (*.csv)"),
            "json": self.tr("JSON 文件 (*.json)"),
            "xlsx": self.tr("Excel 工作簿 (*.xlsx)"),
        }
        kind = self.current_type()
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("导出数据"), self.data_output_edit.text().strip(), filters.get(kind, "")
        )
        if path:
            ext = ".csv" if kind == "csv" else ".json" if kind == "json" else ".xlsx"
            p = Path(path)
            if p.suffix.lower() != ext:
                p = p.with_suffix(ext)
            self.data_output_edit.setText(str(p))
