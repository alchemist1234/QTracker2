"""Analysis parameter panel with validation, presets and preview status."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.config import list_presets, load_preset, save_preset, Preset, delete_preset
from qtracker.core.models import FrameRange, ROI, VideoMeta
from qtracker.core.params import (
    AnalysisParams,
    BilateralParams,
    DetectionMode,
    DetectionParams,
    TrackingParams,
)
from qtracker.ui.panels.calibration_panel import CalibrationPanel
from qtracker.ui.panels.display_panel import DisplayPanel

logger = logging.getLogger(__name__)


def _spin(parent, minimum, maximum, step=1, suffix="") -> QSpinBox:
    spin = QSpinBox(parent)
    spin.setRange(int(minimum), int(maximum))
    spin.setSingleStep(int(step))
    if suffix:
        spin.setSuffix(suffix)
    return spin


def _dspin(parent, minimum, maximum, decimals=2, step=0.1, suffix="") -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(float(minimum), float(maximum))
    spin.setDecimals(int(decimals))
    spin.setSingleStep(float(step))
    if suffix:
        spin.setSuffix(suffix)
    return spin


class ParameterPanel(QWidget):
    sig_params_changed = Signal(object)
    sig_frame_range_changed = Signal(object)
    sig_roi_requested = Signal(str)
    sig_roi_clear_requested = Signal(str)
    sig_analysis_requested = Signal()
    sig_cancel_requested = Signal()
    sig_preset_changed = Signal(str)
    sig_preview_toggled = Signal(bool)
    sig_error = Signal(str)

    def __init__(self, parent: QWidget | None = None, *, presets_dir=None, bundled_presets_dir=None):
        super().__init__(parent)
        from qtracker import app_paths
        self._presets_dir = Path(presets_dir) if presets_dir is not None else app_paths.presets_dir()
        self._bundled_dir = (
            Path(bundled_presets_dir)
            if bundled_presets_dir is not None
            else app_paths.bundled_presets_dir()
        )
        self._loading = False
        self._params = AnalysisParams()
        self._current_preset_slug: str | None = None
        self._meta: VideoMeta | None = None
        self._analysis_running = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        outer.addWidget(self.tabs, 1)

        # Analysis tab
        self.analysis_tab = QWidget(self)
        tab_layout = QVBoxLayout(self.analysis_tab)
        tab_layout.setContentsMargins(4, 4, 4, 4)
        preset_row = QHBoxLayout()
        self.preset_combo = QComboBox(self.analysis_tab)
        self.save_preset_button = QPushButton(self.tr("保存为…"), self.analysis_tab)
        self.delete_preset_button = QPushButton(self.tr("删除"), self.analysis_tab)
        self.import_preset_button = QPushButton(self.tr("导入…"), self.analysis_tab)
        self.export_preset_button = QPushButton(self.tr("导出…"), self.analysis_tab)
        preset_row.addWidget(QLabel(self.tr("预设"), self.analysis_tab))
        preset_row.addWidget(self.preset_combo, 1)
        for b in (self.save_preset_button, self.delete_preset_button, self.import_preset_button, self.export_preset_button):
            preset_row.addWidget(b)
        tab_layout.addLayout(preset_row)
        self.error_label = QLabel("", self.analysis_tab)
        self.error_label.setStyleSheet("color: #d33;")
        self.error_label.setWordWrap(True)
        tab_layout.addWidget(self.error_label)

        scroll = QScrollArea(self.analysis_tab)
        scroll.setWidgetResizable(True)
        self.analysis_content = QWidget(scroll)
        content_layout = QVBoxLayout(self.analysis_content)
        scroll.setWidget(self.analysis_content)
        tab_layout.addWidget(scroll, 1)

        range_box = QGroupBox(self.tr("范围"), self.analysis_content)
        rf = QFormLayout(range_box)
        range_row = QHBoxLayout()
        self.start_frame_spin = _spin(range_box, 1, 1_000_000)
        self.end_frame_spin = _spin(range_box, 1, 1_000_000)
        range_row.addWidget(QLabel(self.tr("起始帧"), range_box))
        range_row.addWidget(self.start_frame_spin)
        range_row.addWidget(QLabel(self.tr("结束帧"), range_box))
        range_row.addWidget(self.end_frame_spin)
        rf.addRow(self.tr("帧范围"), range_row)
        roi_row = QHBoxLayout()
        self.roi_label = QLabel(self.tr("整帧"), range_box)
        self.roi_button = QPushButton(self.tr("框选分析区域"), range_box)
        self.roi_clear_button = QPushButton(self.tr("清除"), range_box)
        roi_row.addWidget(self.roi_label, 1)
        roi_row.addWidget(self.roi_button)
        roi_row.addWidget(self.roi_clear_button)
        rf.addRow(self.tr("分析 ROI"), roi_row)
        content_layout.addWidget(range_box)

        det_box = QGroupBox(self.tr("检测"), self.analysis_content)
        df = QFormLayout(det_box)
        self.mode_combo = QComboBox(det_box)
        for label, value in (
            ("阈值", DetectionMode.THRESHOLD.value),
            ("大津 Otsu", DetectionMode.OTSU.value),
            ("自适应", DetectionMode.ADAPTIVE.value),
            ("梯度（兼容旧版）", DetectionMode.GRADIENT.value),
        ):
            self.mode_combo.addItem(label, value)
        df.addRow(self.tr("模式"), self.mode_combo)
        self.threshold_spin = _spin(det_box, 0, 255)
        df.addRow(self.tr("阈值"), self.threshold_spin)
        self.invert_check = QCheckBox(self.tr("反相"), det_box)
        df.addRow("", self.invert_check)
        self.background_correction_check = QCheckBox(self.tr("背景校正"), det_box)
        df.addRow("", self.background_correction_check)
        self.background_kernel_spin = _spin(det_box, 3, 999, 2)
        df.addRow(self.tr("背景核"), self.background_kernel_spin)
        self.apply_hist_eq_check = QCheckBox(self.tr("直方图均衡 / CLAHE"), det_box)
        df.addRow("", self.apply_hist_eq_check)
        self.clahe_spin = _dspin(det_box, 0.0, 100.0, 2, 0.5)
        df.addRow(self.tr("CLAHE 限幅"), self.clahe_spin)
        self.gaussian_spin = _spin(det_box, 0, 99, 2)
        df.addRow(self.tr("高斯核"), self.gaussian_spin)
        self.median_spin = _spin(det_box, 0, 99, 2)
        df.addRow(self.tr("中值核"), self.median_spin)
        self.bilateral_check = QCheckBox(self.tr("双边滤波（较慢）"), det_box)
        df.addRow("", self.bilateral_check)
        self.bilateral_diameter_spin = _spin(det_box, 1, 51, 2)
        self.bilateral_color_spin = _spin(det_box, 1, 255)
        self.bilateral_space_spin = _spin(det_box, 1, 255)
        df.addRow(self.tr("双边直径"), self.bilateral_diameter_spin)
        df.addRow(self.tr("双边颜色σ"), self.bilateral_color_spin)
        df.addRow(self.tr("双边空间σ"), self.bilateral_space_spin)
        self.opening_spin = _spin(det_box, 0, 99, 2)
        self.closing_spin = _spin(det_box, 0, 99, 2)
        df.addRow(self.tr("开运算"), self.opening_spin)
        df.addRow(self.tr("闭运算"), self.closing_spin)
        self.min_area_spin = _dspin(det_box, 0.0, 1e9, 2, 1.0)
        self.max_area_spin = _dspin(det_box, 0.01, 1e9, 2, 1.0)
        df.addRow(self.tr("最小面积"), self.min_area_spin)
        df.addRow(self.tr("最大面积"), self.max_area_spin)
        self.subpixel_check = QCheckBox(self.tr("亚像素质心"), det_box)
        df.addRow("", self.subpixel_check)
        self.split_check = QCheckBox(self.tr("粘连粒子分裂"), det_box)
        df.addRow("", self.split_check)
        self.split_radius_spin = _dspin(det_box, 0.01, 500.0, 2, 0.5)
        df.addRow(self.tr("分裂半径"), self.split_radius_spin)
        self.adaptive_block_spin = _spin(det_box, 3, 999, 2)
        self.adaptive_c_spin = _dspin(det_box, -100.0, 100.0, 2, 0.5)
        df.addRow(self.tr("自适应块大小"), self.adaptive_block_spin)
        df.addRow(self.tr("自适应 C"), self.adaptive_c_spin)
        self.sobel_kernel_spin = _spin(det_box, 3, 99, 2)
        self.sobel_threshold_spin = _dspin(det_box, 0.0, 1e6, 2, 0.5)
        self.derivative_combo = QComboBox(det_box)
        self.derivative_combo.addItem("一阶", 1)
        self.derivative_combo.addItem("二阶", 2)
        df.addRow(self.tr("Sobel 核"), self.sobel_kernel_spin)
        df.addRow(self.tr("Sobel 阈值"), self.sobel_threshold_spin)
        df.addRow(self.tr("导数阶"), self.derivative_combo)
        content_layout.addWidget(det_box)

        track_box = QGroupBox(self.tr("跟踪"), self.analysis_content)
        tf = QFormLayout(track_box)
        self.search_radius_spin = _dspin(track_box, 0.01, 1e6, 2, 1.0)
        self.max_missing_spin = _spin(track_box, 0, 1_000_000)
        self.min_confirm_spin = _spin(track_box, 1, 1000)
        self.prediction_combo = QComboBox(track_box)
        self.prediction_combo.addItem("恒速", "constant_velocity")
        self.prediction_combo.addItem("无预测", "none")
        self.process_noise_spin = _dspin(track_box, 0.0, 1e6, 3, 0.1)
        self.measurement_noise_spin = _dspin(track_box, 0.0001, 1e6, 3, 0.1)
        tf.addRow(self.tr("搜索半径 (px)"), self.search_radius_spin)
        tf.addRow(self.tr("最大丢失帧数"), self.max_missing_spin)
        tf.addRow(self.tr("最小确认帧数"), self.min_confirm_spin)
        tf.addRow(self.tr("预测"), self.prediction_combo)
        tf.addRow(self.tr("过程噪声"), self.process_noise_spin)
        tf.addRow(self.tr("观测噪声"), self.measurement_noise_spin)
        content_layout.addWidget(track_box)
        content_layout.addStretch(1)

        footer = QHBoxLayout()
        self.auto_preview_check = QCheckBox(self.tr("自动预览"), self.analysis_tab)
        self.auto_preview_check.setChecked(True)
        self.preview_label = QLabel(self.tr("预览：未生成"), self.analysis_tab)
        self.start_button = QPushButton(self.tr("开始分析"), self.analysis_tab)
        self.cancel_button = QPushButton(self.tr("取消"), self.analysis_tab)
        self.cancel_button.setVisible(False)
        footer.addWidget(self.auto_preview_check)
        footer.addWidget(self.preview_label, 1)
        footer.addWidget(self.start_button)
        footer.addWidget(self.cancel_button)
        tab_layout.addLayout(footer)

        self.tabs.addTab(self.analysis_tab, self.tr("分析"))
        self.display_panel = DisplayPanel(self)
        self.calibration_panel = CalibrationPanel(self)
        self.tabs.addTab(self.display_panel, self.tr("显示"))
        self.tabs.addTab(self.calibration_panel, self.tr("校准"))

        self._connect_analysis_controls()
        self.display_panel.sig_error.connect(self._on_error)
        self.calibration_panel.sig_calibration_changed.connect(self._on_calibration_changed)

        self.save_preset_button.clicked.connect(self._save_preset_dialog)
        self.delete_preset_button.clicked.connect(self.delete_current_preset)
        self.import_preset_button.clicked.connect(self._import_preset_dialog)
        self.export_preset_button.clicked.connect(self._export_preset_dialog)
        self.preset_combo.activated.connect(self._on_preset_selected)
        self.start_button.clicked.connect(self.sig_analysis_requested)
        self.cancel_button.clicked.connect(self.sig_cancel_requested)
        self.roi_button.clicked.connect(lambda: self.sig_roi_requested.emit("analysis"))
        self.roi_clear_button.clicked.connect(lambda: self.sig_roi_clear_requested.emit("analysis"))
        self.auto_preview_check.toggled.connect(self.sig_preview_toggled)

        self.reload_presets()
        self.set_params(self._params)

    # ----- wiring --------------------------------------------------------
    def _connect_analysis_controls(self) -> None:
        widgets = [
            self.mode_combo,
            self.prediction_combo,
            self.derivative_combo,
        ]
        for combo in widgets:
            combo.currentIndexChanged.connect(self._on_control_changed)
        checks = [
            self.invert_check,
            self.background_correction_check,
            self.apply_hist_eq_check,
            self.bilateral_check,
            self.subpixel_check,
            self.split_check,
        ]
        for check in checks:
            check.toggled.connect(self._on_control_changed)
        spins = [
            self.threshold_spin,
            self.background_kernel_spin,
            self.clahe_spin,
            self.gaussian_spin,
            self.median_spin,
            self.bilateral_diameter_spin,
            self.bilateral_color_spin,
            self.bilateral_space_spin,
            self.opening_spin,
            self.closing_spin,
            self.min_area_spin,
            self.max_area_spin,
            self.split_radius_spin,
            self.adaptive_block_spin,
            self.adaptive_c_spin,
            self.sobel_kernel_spin,
            self.sobel_threshold_spin,
            self.search_radius_spin,
            self.max_missing_spin,
            self.min_confirm_spin,
            self.process_noise_spin,
            self.measurement_noise_spin,
        ]
        for spin in spins:
            spin.valueChanged.connect(self._on_control_changed)
        self.start_frame_spin.valueChanged.connect(self._on_range_changed)
        self.end_frame_spin.valueChanged.connect(self._on_range_changed)

    def _on_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.sig_error.emit(message)

    def _on_calibration_changed(self, calibration) -> None:
        self.display_panel.set_calibration(calibration)

    # ----- context / setters --------------------------------------------
    def set_meta(self, meta: VideoMeta | None) -> None:
        self._meta = meta
        self._loading = True
        try:
            count = int(meta.frame_count) if meta and meta.frame_count and meta.frame_count > 0 else 1
            was_placeholder = self.end_frame_spin.maximum() <= 1
            self.start_frame_spin.setRange(1, count)
            self.end_frame_spin.setRange(1, count)
            if meta and meta.frame_count and meta.frame_count > 0 and was_placeholder:
                self.start_frame_spin.setValue(1)
                self.end_frame_spin.setValue(count)
        finally:
            self._loading = False

    def set_context(
        self,
        *,
        params: AnalysisParams | None = None,
        frame_range: FrameRange | None = None,
        analysis_roi: ROI | None = None,
        meta: VideoMeta | None = None,
    ) -> None:
        if meta is not None:
            self.set_meta(meta)
        if params is not None:
            self.set_params(params)
        self.set_frame_range(frame_range)
        self.set_analysis_roi(analysis_roi)

    def set_frame_range(self, frame_range: FrameRange | None) -> None:
        self._loading = True
        try:
            count = int(self._meta.frame_count) if self._meta and self._meta.frame_count else None
            if frame_range is None:
                start, end = 1, (count or 1)
            else:
                start, end = frame_range.start + 1, frame_range.end
            if self._meta and self._meta.frame_count:
                self.start_frame_spin.setRange(1, int(self._meta.frame_count))
                self.end_frame_spin.setRange(1, int(self._meta.frame_count))
                start = max(1, min(start, int(self._meta.frame_count)))
                end = max(start, min(end, int(self._meta.frame_count)))
            self.start_frame_spin.setValue(start)
            self.end_frame_spin.setValue(end)
        finally:
            self._loading = False

    def set_analysis_roi(self, roi: ROI | None) -> None:
        if roi is None:
            self.roi_label.setText(self.tr("整帧"))
        else:
            self.roi_label.setText(f"x={roi.x}, y={roi.y}, w={roi.w}, h={roi.h}")

    def set_params(self, params: AnalysisParams, *, frame_range: FrameRange | None = None, analysis_roi: ROI | None = None) -> None:
        self._loading = True
        try:
            self._params = params.model_copy(deep=True)
            d = params.detection
            t = params.tracking
            idx = self.mode_combo.findData(d.mode.value)
            self.mode_combo.setCurrentIndex(max(0, idx))
            self.threshold_spin.setValue(int(d.threshold))
            self.invert_check.setChecked(bool(d.invert))
            self.background_correction_check.setChecked(bool(d.background_correction))
            self.background_kernel_spin.setValue(int(d.background_kernel))
            self.apply_hist_eq_check.setChecked(bool(d.apply_hist_eq))
            self.clahe_spin.setValue(float(d.clahe_clip) if d.clahe_clip is not None else 0.0)
            self.gaussian_spin.setValue(int(d.gaussian_blur))
            self.median_spin.setValue(int(d.median_blur))
            bilateral = d.bilateral
            self.bilateral_check.setChecked(bool(bilateral and bilateral.enabled))
            if bilateral is not None:
                self.bilateral_diameter_spin.setValue(int(bilateral.diameter or 1))
                self.bilateral_color_spin.setValue(int(bilateral.sigma_color))
                self.bilateral_space_spin.setValue(int(bilateral.sigma_space))
            self.opening_spin.setValue(int(d.opening_size))
            self.closing_spin.setValue(int(d.closing_size))
            self.min_area_spin.setValue(float(d.min_area))
            self.max_area_spin.setValue(float(d.max_area))
            self.subpixel_check.setChecked(bool(d.subpixel))
            self.split_check.setChecked(bool(d.split_enabled))
            self.split_radius_spin.setValue(float(d.split_radius))
            self.adaptive_block_spin.setValue(int(d.adaptive_block_size))
            self.adaptive_c_spin.setValue(float(d.adaptive_c))
            self.sobel_kernel_spin.setValue(int(d.sobel_kernel_size))
            self.sobel_threshold_spin.setValue(float(d.sobel_threshold))
            idx = self.derivative_combo.findData(int(d.derivative_order))
            self.derivative_combo.setCurrentIndex(max(0, idx))
            self.search_radius_spin.setValue(float(t.search_radius_px))
            self.max_missing_spin.setValue(int(t.max_missing_frames))
            self.min_confirm_spin.setValue(int(t.min_confirm_frames))
            idx = self.prediction_combo.findData(t.prediction)
            self.prediction_combo.setCurrentIndex(max(0, idx))
            self.process_noise_spin.setValue(float(t.process_noise))
            self.measurement_noise_spin.setValue(float(t.measurement_noise))
            if frame_range is not None:
                self.set_frame_range(frame_range)
            self._update_mode_widgets()
        finally:
            self._loading = False

    def set_frame_range_from_controller(self, frame_range: FrameRange | None, meta: VideoMeta | None = None) -> None:
        if meta is not None:
            self._meta = meta
        self.set_frame_range(frame_range)
        self._loading = True
        try:
            if meta is not None:
                count = int(meta.frame_count) if meta.frame_count else 1
                self.start_frame_spin.setRange(1, count)
                self.end_frame_spin.setRange(1, count)
        finally:
            self._loading = False

    def set_display(self, display) -> None:
        self.display_panel.set_display(display)
        self.auto_preview_check.setEnabled(True)

    def set_auto_preview(self, enabled: bool) -> None:
        self._loading = True
        try:
            self.auto_preview_check.setChecked(bool(enabled))
        finally:
            self._loading = False

    def set_analysis_running(self, running: bool) -> None:
        self._analysis_running = bool(running)
        self.analysis_content.setEnabled(not running)
        self.start_preset_enabled(not running)
        self.start_button.setVisible(not running)
        self.cancel_button.setVisible(running)
        self.start_button.setText(self.tr("分析中…") if running else self.tr("开始分析"))

    def start_preset_enabled(self, enabled: bool) -> None:
        for w in (self.preset_combo, self.save_preset_button, self.delete_preset_button, self.import_preset_button, self.export_preset_button):
            w.setEnabled(enabled)

    def set_preview_status(self, text: str) -> None:
        self.preview_label.setText(text)

    def set_validation_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.start_button.setEnabled(not bool(message))

    def params(self) -> AnalysisParams:
        return self._params.model_copy(deep=True)

    def _update_mode_widgets(self) -> None:
        mode = self.mode_combo.currentData()
        is_threshold = mode == DetectionMode.THRESHOLD.value
        is_adaptive = mode == DetectionMode.ADAPTIVE.value
        is_gradient = mode == DetectionMode.GRADIENT.value
        self.threshold_spin.setEnabled(is_threshold and not self._analysis_running)
        self.adaptive_block_spin.setEnabled(is_adaptive)
        self.adaptive_c_spin.setEnabled(is_adaptive)
        for w in (self.sobel_kernel_spin, self.sobel_threshold_spin, self.derivative_combo):
            w.setEnabled(is_gradient)
        self.background_kernel_spin.setEnabled(self.background_correction_check.isChecked())
        self.clahe_spin.setEnabled(self.apply_hist_eq_check.isChecked())
        self.split_radius_spin.setEnabled(self.split_check.isChecked())
        for w in (
            self.bilateral_diameter_spin,
            self.bilateral_color_spin,
            self.bilateral_space_spin,
        ):
            w.setEnabled(self.bilateral_check.isChecked())

    def _build_params(self) -> AnalysisParams:
        mode = DetectionMode(str(self.mode_combo.currentData()))
        gaussian = int(self.gaussian_spin.value())
        median = int(self.median_spin.value())
        opening = int(self.opening_spin.value())
        closing = int(self.closing_spin.value())
        # auto-correct even kernel spin values to nearest lower odd (except 0)
        def odd(value: int, allow_one: bool = False) -> int:
            if value <= 0:
                return 0
            if allow_one and value == 1:
                return 1
            if value % 2 == 0:
                value = max(1, value - 1)
            return value
        gaussian = 0 if gaussian <= 0 else odd(gaussian)
        median = 0 if median <= 1 else odd(median, allow_one=False)
        opening = 0 if opening <= 1 else odd(opening)
        closing = 0 if closing <= 1 else odd(closing)
        bilateral = None
        if self.bilateral_check.isChecked():
            diam = odd(max(1, int(self.bilateral_diameter_spin.value())))
            bilateral = BilateralParams(
                diameter=max(1, diam),
                sigma_color=max(1, int(self.bilateral_color_spin.value())),
                sigma_space=max(1, int(self.bilateral_space_spin.value())),
                enabled=True,
            )
        clahe = float(self.clahe_spin.value()) if self.apply_hist_eq_check.isChecked() and self.clahe_spin.value() > 0 else None
        detection = DetectionParams(
            mode=mode,
            threshold=int(self.threshold_spin.value()),
            invert=bool(self.invert_check.isChecked()),
            apply_hist_eq=bool(self.apply_hist_eq_check.isChecked()),
            clahe_clip=clahe,
            gaussian_blur=gaussian,
            median_blur=median,
            bilateral=bilateral,
            background_correction=bool(self.background_correction_check.isChecked()),
            background_kernel=odd(max(3, int(self.background_kernel_spin.value()))),
            opening_size=opening,
            closing_size=closing,
            min_area=float(self.min_area_spin.value()),
            max_area=float(self.max_area_spin.value()),
            split_enabled=bool(self.split_check.isChecked()),
            split_radius=float(self.split_radius_spin.value()),
            subpixel=bool(self.subpixel_check.isChecked()),
            adaptive_block_size=odd(max(3, int(self.adaptive_block_spin.value()))),
            adaptive_c=float(self.adaptive_c_spin.value()),
            sobel_kernel_size=odd(max(3, int(self.sobel_kernel_spin.value()))),
            sobel_threshold=float(self.sobel_threshold_spin.value()),
            derivative_order=int(self.derivative_combo.currentData() or 1),
        )
        tracking = TrackingParams(
            search_radius_px=float(self.search_radius_spin.value()),
            max_missing_frames=int(self.max_missing_spin.value()),
            min_confirm_frames=int(self.min_confirm_spin.value()),
            prediction=str(self.prediction_combo.currentData() or "constant_velocity"),
            process_noise=float(self.process_noise_spin.value()),
            measurement_noise=float(self.measurement_noise_spin.value()),
        )
        return AnalysisParams(detection=detection, tracking=tracking)

    def _on_control_changed(self, *_args) -> None:
        if self._loading:
            return
        self._update_mode_widgets()
        try:
            params = self._build_params()
        except Exception as exc:
            self.set_validation_error(str(exc))
            return
        self.error_label.setText("")
        self.start_button.setEnabled(True)
        self._params = params
        self.sig_params_changed.emit(params.model_copy(deep=True))

    def _on_range_changed(self, *_args) -> None:
        if self._loading:
            return
        start = int(self.start_frame_spin.value())
        end = int(self.end_frame_spin.value())
        count = int(self._meta.frame_count) if self._meta and self._meta.frame_count else None
        if end < start:
            self.set_validation_error(self.tr("结束帧必须 >= 起始帧"))
            return
        if count is not None and end > count:
            self.set_validation_error(self.tr("结束帧超出视频总帧数"))
            return
        frame_range = FrameRange(start - 1, end)
        self.set_validation_error("")
        self.sig_frame_range_changed.emit(frame_range)

    # ----- presets -------------------------------------------------------
    def reload_presets(self) -> None:
        try:
            self._presets = list_presets(self._presets_dir, self._bundled_dir)
        except Exception as exc:
            self._presets = []
            self.error_label.setText(str(exc))
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        for info in self._presets:
            label = info.name + ("" if info.builtin else " ★")
            self.preset_combo.addItem(label, info.slug)
            idx = self.preset_combo.count() - 1
            self.preset_combo.setItemData(idx, info.description, 3)
        self.preset_combo.blockSignals(False)
        if self._current_preset_slug:
            idx = self.preset_combo.findData(self._current_preset_slug)
            if idx >= 0:
                self.preset_combo.setCurrentIndex(idx)

    def preset_infos(self):
        return list(self._presets)

    def set_presets_dir(self, presets_dir, bundled_presets_dir=None) -> None:
        self._presets_dir = Path(presets_dir)
        if bundled_presets_dir is not None:
            self._bundled_dir = Path(bundled_presets_dir)
        self.reload_presets()

    def select_preset(self, slug: str) -> bool:
        info = next((i for i in self._presets if i.slug == slug), None)
        if info is None:
            self.error_label.setText(self.tr("预设不存在：{slug}").format(slug=slug))
            return False
        try:
            preset = load_preset(info.path)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False
        self._current_preset_slug = slug
        idx = self.preset_combo.findData(slug)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.set_params(preset.analysis)
        if preset.display is not None:
            self.display_panel.set_display(preset.display)
            self.display_panel.sig_display_changed.emit(preset.display.model_copy(deep=True))
        self.sig_preset_changed.emit(slug)
        self.sig_params_changed.emit(self._params.model_copy(deep=True))
        return True

    def _on_preset_selected(self, index: int) -> None:
        slug = self.preset_combo.itemData(index)
        if slug:
            self.select_preset(str(slug))

    def current_preset_slug(self) -> str | None:
        return self._current_preset_slug

    def set_current_preset_slug(self, slug: str | None) -> None:
        self._current_preset_slug = slug
        if slug:
            idx = self.preset_combo.findData(slug)
            if idx >= 0:
                self.preset_combo.blockSignals(True)
                self.preset_combo.setCurrentIndex(idx)
                self.preset_combo.blockSignals(False)

    def _slug_for_name(self, name: str) -> str:
        base = "".join(
            ch.lower() if ch.isascii() and ch.isalnum() else "-" for ch in name
        ).strip("-")
        if not base:
            base = "preset"
        existing = {info.slug for info in self._presets}
        slug = base
        counter = 2
        while slug in existing:
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    def save_preset_as(self, name: str, description: str = "") -> bool:
        name = name.strip()
        if not name:
            self.error_label.setText(self.tr("预设名称不能为空"))
            return False
        try:
            slug = None
            for info in self._presets:
                if info.builtin:
                    continue
                try:
                    existing = load_preset(info.path)
                except Exception:
                    continue
                if existing.name == name:
                    slug = info.slug
                    break
            if slug is None:
                slug = self._slug_for_name(name)
            preset = Preset(name=name, description=description, analysis=self._build_params(), display=self.display_panel.display())
            save_preset(self._presets_dir, slug, preset)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False
        self._current_preset_slug = slug
        self.reload_presets()
        self.sig_preset_changed.emit(slug)
        return True

    def save_preset(self, name: str, description: str = "") -> bool:
        return self.save_preset_as(name, description)

    def _save_preset_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, self.tr("保存为预设"), self.tr("预设名称"))
        if not ok or not name.strip():
            return
        self.save_preset_as(name.strip())

    def delete_current_preset(self) -> bool:
        slug = self._current_preset_slug
        info = next((i for i in self._presets if i.slug == slug), None)
        if info is None or info.builtin:
            self.error_label.setText(self.tr("内置预设不可删除"))
            return False
        try:
            delete_preset(self._presets_dir, slug)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False
        self._current_preset_slug = None
        self.reload_presets()
        return True

    def import_preset(self, path: str | Path) -> bool:
        try:
            preset = load_preset(path)
            slug = self._slug_for_name(preset.name)
            save_preset(self._presets_dir, slug, preset)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False
        self.reload_presets()
        self.select_preset(slug)
        return True

    def export_preset(self, slug: str, path: str | Path) -> bool:
        info = next((i for i in self._presets if i.slug == slug), None)
        if info is None:
            self.error_label.setText(self.tr("预设不存在"))
            return False
        try:
            preset = load_preset(info.path)
            Path(path).write_text(preset.model_dump_json(indent=2), encoding="utf-8")
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False
        return True

    def _import_preset_dialog(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("导入预设"), "", self.tr("QTracker 预设 (*.qpreset);;所有文件 (*)")
        )
        if path:
            self.import_preset(path)

    def _export_preset_dialog(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        slug = self._current_preset_slug
        if not slug:
            self.error_label.setText(self.tr("请先选择预设"))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("导出预设"), f"{slug}.qpreset", self.tr("QTracker 预设 (*.qpreset)")
        )
        if path:
            self.export_preset(slug, path)
