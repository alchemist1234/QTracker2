"""Analysis parameter panel with smart simple mode, validation, presets, preview and diagnostics."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.config import Preset, delete_preset, list_presets, load_preset, save_preset
from qtracker.core.detection.autotune import (
    AutoTuneResult,
    DiagnosticHint,
    ImageProfile,
    SemanticAnalysisConfig,
    compile_semantic_to_params,
    extract_semantic_from_params,
)
from qtracker.core.models import ROI, FrameRange, VideoMeta
from qtracker.core.params import (
    AnalysisParams,
    BilateralParams,
    DetectionMode,
    DetectionParams,
    TrackingParams,
)
from qtracker.ui.panels.calibration_panel import CalibrationPanel
from qtracker.ui.panels.display_panel import DisplayPanel
from qtracker.ui.theme import themed_icon
from qtracker.ui.widgets.wheel_guard import install_wheel_guard

logger = logging.getLogger(__name__)


def _spin(parent, minimum, maximum, step=1, suffix="") -> QSpinBox:
    spin = QSpinBox(parent)
    spin.setRange(int(minimum), int(maximum))
    spin.setSingleStep(int(step))
    spin.setMinimumWidth(64)
    if suffix:
        spin.setSuffix(suffix)
    return spin


def _dspin(parent, minimum, maximum, decimals=2, step=0.1, suffix="") -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(float(minimum), float(maximum))
    spin.setDecimals(int(decimals))
    spin.setSingleStep(float(step))
    spin.setMinimumWidth(64)
    if suffix:
        spin.setSuffix(suffix)
    return spin


def _setup_form(form: QFormLayout) -> None:
    form.setContentsMargins(6, 5, 6, 5)
    form.setHorizontalSpacing(8)
    form.setVerticalSpacing(5)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)


def _expanding_button(button: QPushButton) -> QPushButton:
    button.setMinimumWidth(40)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return button


class _AutoHideLabel(QLabel):
    """QLabel that hides itself whenever its text becomes empty."""

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.setVisible(bool(text))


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
    sig_autotune_requested = Signal()
    sig_sample_pick_requested = Signal()
    sig_undo_autotune_requested = Signal()
    sig_panel_mode_changed = Signal(str)
    sig_info = Signal(str)
    sig_toast = Signal(str, str)

    def __init__(self, parent: QWidget | None = None, *, presets_dir=None, bundled_presets_dir=None):
        super().__init__(parent)
        from qtracker import app_paths

        self._presets_dir = Path(presets_dir) if presets_dir is not None else app_paths.presets_dir()
        self._bundled_dir = (
            Path(bundled_presets_dir) if bundled_presets_dir is not None else app_paths.bundled_presets_dir()
        )
        self._loading = False
        self._params = AnalysisParams()
        self._current_preset_slug: str | None = None
        self._meta: VideoMeta | None = None
        self._analysis_running = False
        self._autotune_running = False
        self._smart_available = True
        self._panel_mode: str = "simple"
        self._last_profile: ImageProfile | None = None
        self._has_autotune_result = False
        self._autotune_semantic: SemanticAnalysisConfig | None = None
        self._diagnosis_hints: list[DiagnosticHint] = []
        self.confirm_delete_preset = None
        self.confirm_overwrite_preset = None

        self.setMinimumWidth(240)
        self.setMaximumWidth(360)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget(self)
        outer.addWidget(self.tabs, 1)

        # ----- Analysis tab -----------------------------------------------
        self.analysis_tab = QWidget(self)
        tab_layout = QVBoxLayout(self.analysis_tab)
        tab_layout.setContentsMargins(6, 6, 6, 6)
        tab_layout.setSpacing(6)

        # Mode switch: simple vs expert segmented buttons
        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(4)
        self.mode_simple_button = QPushButton(self.tr("智能简明"), self.analysis_tab)
        self.mode_expert_button = QPushButton(self.tr("专业完整"), self.analysis_tab)
        for btn in (self.mode_simple_button, self.mode_expert_button):
            btn.setCheckable(True)
            btn.setFlat(False)
            btn.setMinimumWidth(0)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.mode_button_group = QButtonGroup(self)
        self.mode_button_group.setExclusive(True)
        self.mode_button_group.addButton(self.mode_simple_button)
        self.mode_button_group.addButton(self.mode_expert_button)
        self.mode_simple_button.setChecked(True)
        mode_row.addWidget(self.mode_simple_button, 1)
        mode_row.addWidget(self.mode_expert_button, 1)
        tab_layout.addLayout(mode_row)
        self.mode_simple_button.clicked.connect(lambda: self.set_panel_mode("simple", emit=True))
        self.mode_expert_button.clicked.connect(lambda: self.set_panel_mode("expert", emit=True))

        # Preset selector with compact icon-only save/delete actions on the same row
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(4)
        self.preset_combo = QComboBox(self.analysis_tab)
        self.preset_combo.setMinimumWidth(64)
        self.preset_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(8)
        self.preset_combo.setPlaceholderText(self.tr("自定义参数"))
        self.save_preset_button = QToolButton(self.analysis_tab)
        self.delete_preset_button = QToolButton(self.analysis_tab)
        for button, icon_name, text, tooltip in (
            (self.save_preset_button, "preset_save", self.tr("保存预设"), self.tr("保存预设")),
            (self.delete_preset_button, "preset_delete", self.tr("删除"), self.tr("删除预设")),
        ):
            button.setIcon(themed_icon(icon_name))
            button.setIconSize(QSize(18, 18))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setAutoRaise(True)
            button.setText(text)
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setFixedSize(26, 26)
        preset_row.addWidget(QLabel(self.tr("预设"), self.analysis_tab))
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.save_preset_button)
        preset_row.addWidget(self.delete_preset_button)
        tab_layout.addLayout(preset_row)

        # Smart actions: three equally sized buttons in one row
        smart_row = QHBoxLayout()
        smart_row.setContentsMargins(0, 0, 0, 0)
        smart_row.setSpacing(4)
        self.autotune_button = _expanding_button(QPushButton(self.tr("智能推荐"), self.analysis_tab))
        self.autotune_button.setToolTip(self.tr("自动分析抽样画面的明暗极性、光照不均、噪声与典型粒径，生成推荐参数"))
        self.sample_pick_button = _expanding_button(QPushButton(self.tr("拾取调参"), self.analysis_tab))
        self.sample_pick_button.setCheckable(True)
        self.sample_pick_button.setToolTip(
            self.tr("在画布上点击或框选 1~3 个目标粒子（Alt+点击可标记噪点/背景），自动反推参数")
        )
        self.undo_autotune_button = _expanding_button(QPushButton(self.tr("撤销推荐"), self.analysis_tab))
        self.undo_autotune_button.setEnabled(False)
        smart_row.addWidget(self.autotune_button, 1)
        smart_row.addWidget(self.sample_pick_button, 1)
        smart_row.addWidget(self.undo_autotune_button, 1)
        tab_layout.addLayout(smart_row)

        self.error_label = _AutoHideLabel("", self.analysis_tab)
        self.error_label.setStyleSheet("color: #d33;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        tab_layout.addWidget(self.error_label)

        # Paged parameter views: each page has its own scroll area so the scrollbar
        # range always matches the currently visible mode.
        self.content_stack = QStackedWidget(self.analysis_tab)
        self.content_stack.setMinimumWidth(0)
        tab_layout.addWidget(self.content_stack, 1)

        self.simple_content = self._build_simple_page()
        self.analysis_content = self._build_expert_page()
        self._simple_scroll = self._wrap_scroll(self.simple_content)
        self._expert_scroll = self._wrap_scroll(self.analysis_content)
        self.content_stack.addWidget(self._simple_scroll)
        self.content_stack.addWidget(self._expert_scroll)
        self.content_stack.setCurrentIndex(0)

        # Diagnosis bar (always visible, below scroll)
        self.diagnosis_container = QFrame(self.analysis_tab)
        self.diagnosis_layout = QVBoxLayout(self.diagnosis_container)
        self.diagnosis_layout.setContentsMargins(4, 4, 4, 4)
        self.diagnosis_layout.setSpacing(4)
        self.diagnosis_container.hide()
        tab_layout.addWidget(self.diagnosis_container)

        # Footer: preview status row + prominent action row
        preview_row = QHBoxLayout()
        preview_row.setContentsMargins(0, 0, 0, 0)
        preview_row.setSpacing(8)
        self.auto_preview_check = QCheckBox(self.tr("自动预览"), self.analysis_tab)
        self.auto_preview_check.setChecked(True)
        self.preview_label = QLabel(self.tr("预览：未生成"), self.analysis_tab)
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumWidth(0)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        preview_row.addWidget(self.auto_preview_check)
        preview_row.addWidget(self.preview_label, 1)
        tab_layout.addLayout(preview_row)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(6)
        self.start_button = QPushButton(self.tr("开始分析"), self.analysis_tab)
        self.start_button.setMinimumWidth(132)
        self.start_button.setMaximumWidth(180)
        self.start_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.cancel_button = QPushButton(self.tr("取消"), self.analysis_tab)
        self.cancel_button.setMinimumWidth(72)
        self.cancel_button.setMaximumWidth(120)
        self.cancel_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.cancel_button.setVisible(False)
        action_row.addStretch(1)
        action_row.addWidget(self.start_button)
        action_row.addWidget(self.cancel_button)
        action_row.addStretch(1)
        tab_layout.addLayout(action_row)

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
        self.preset_combo.activated.connect(self._on_preset_selected)
        self.start_button.clicked.connect(self.sig_analysis_requested)
        self.cancel_button.clicked.connect(self.sig_cancel_requested)
        self.roi_button.clicked.connect(lambda: self.sig_roi_requested.emit("analysis"))
        self.roi_clear_button.clicked.connect(lambda: self.sig_roi_clear_requested.emit("analysis"))
        self.auto_preview_check.toggled.connect(self.sig_preview_toggled)
        self.autotune_button.clicked.connect(self._on_autotune_clicked)
        self.sample_pick_button.clicked.connect(self.sig_sample_pick_requested)
        self.undo_autotune_button.clicked.connect(self.sig_undo_autotune_requested)

        self.reload_presets()
        self.set_params(self._params)
        self._wheel_guard = install_wheel_guard(self)

    # ----- page builders -------------------------------------------------
    def _wrap_scroll(self, page: QWidget) -> QScrollArea:
        scroll = QScrollArea(self.content_stack)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _build_simple_page(self) -> QWidget:
        page = QWidget(self.content_stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)

        target_box = QGroupBox(self.tr("1. 目标外观"), page)
        tf = QFormLayout(target_box)
        _setup_form(tf)
        self.simple_polarity_combo = QComboBox(target_box)
        self.simple_polarity_combo.setMinimumWidth(64)
        self.simple_polarity_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.simple_polarity_combo.setMinimumContentsLength(6)
        self.simple_polarity_combo.addItem(self.tr("自动识别（推荐）"), "auto")
        self.simple_polarity_combo.addItem(self.tr("深色背景上的亮粒子/荧光"), "bright_on_dark")
        self.simple_polarity_combo.addItem(self.tr("亮色背景上的暗微球/细胞"), "dark_on_bright")
        tf.addRow(self.tr("粒子明暗"), self.simple_polarity_combo)
        layout.addWidget(target_box)

        size_box = QGroupBox(self.tr("2. 粒子直径"), page)
        size_box.setToolTip(self.tr("单位：像素 (px)"))
        size_form = QFormLayout(size_box)
        _setup_form(size_form)
        self.simple_diameter_min_spin = _dspin(size_box, 1.0, 500.0, 1, 0.5, "")
        self.simple_diameter_max_spin = _dspin(size_box, 2.0, 1000.0, 1, 1.0, "")
        self.simple_diameter_min_spin.setValue(4.0)
        self.simple_diameter_max_spin.setValue(35.0)
        size_form.addRow(self.tr("最小"), self.simple_diameter_min_spin)
        size_form.addRow(self.tr("最大"), self.simple_diameter_max_spin)
        layout.addWidget(size_box)

        sens_box = QGroupBox(self.tr("3. 检测灵敏度"), page)
        sl = QVBoxLayout(sens_box)
        sl.setContentsMargins(6, 5, 6, 5)
        sl.setSpacing(4)
        sens_row = QHBoxLayout()
        sens_row.setContentsMargins(0, 0, 0, 0)
        sens_row.setSpacing(8)
        self.simple_sensitivity_slider = QSlider(Qt.Orientation.Horizontal, sens_box)
        self.simple_sensitivity_slider.setRange(0, 100)
        self.simple_sensitivity_slider.setValue(50)
        self.simple_sensitivity_label = QLabel("50（中 · 平衡）", sens_box)
        self.simple_sensitivity_label.setMinimumWidth(96)
        sens_row.addWidget(self.simple_sensitivity_slider, 1)
        sens_row.addWidget(self.simple_sensitivity_label)
        sl.addLayout(sens_row)
        layout.addWidget(sens_box)

        scene_box = QGroupBox(self.tr("4. 场景增强"), page)
        scv = QVBoxLayout(scene_box)
        scv.setContentsMargins(6, 5, 6, 5)
        scv.setSpacing(4)
        self.simple_uneven_check = QCheckBox(self.tr("光照不均校正"), scene_box)
        self.simple_denoise_check = QCheckBox(self.tr("平滑去噪"), scene_box)
        self.simple_split_check = QCheckBox(self.tr("粘连粒子拆分"), scene_box)
        self.simple_denoise_check.setChecked(True)
        scv.addWidget(self.simple_uneven_check)
        scv.addWidget(self.simple_denoise_check)
        scv.addWidget(self.simple_split_check)
        layout.addWidget(scene_box)

        motion_box = QGroupBox(self.tr("5. 粒子运动特点"), page)
        mf = QFormLayout(motion_box)
        _setup_form(mf)
        self.simple_motion_combo = QComboBox(motion_box)
        self.simple_motion_combo.setMinimumWidth(64)
        self.simple_motion_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.simple_motion_combo.setMinimumContentsLength(5)
        self.simple_motion_combo.addItem(self.tr("慢速 / 微动"), "slow")
        self.simple_motion_combo.addItem(self.tr("中速（默认）"), "medium")
        self.simple_motion_combo.addItem(self.tr("高速 / 剧烈运动"), "fast")
        self.simple_motion_combo.setCurrentIndex(1)
        self.simple_blink_check = QCheckBox(self.tr("允许闪烁/遮挡"), motion_box)
        self.simple_blink_check.setToolTip(self.tr("允许短暂闪烁或遮挡（不轻易断轨）"))
        self.simple_blink_check.setChecked(True)
        mf.addRow(self.tr("典型速度"), self.simple_motion_combo)
        mf.addRow("", self.simple_blink_check)
        layout.addWidget(motion_box)

        self.simple_custom_label = QLabel(
            self.tr("提示：当前参数经过专业模式自定义微调；调整以上简明控件将按简明规则重新生成参数。"),
            page,
        )
        self.simple_custom_label.setWordWrap(True)
        self.simple_custom_label.setMinimumWidth(0)
        self.simple_custom_label.setStyleSheet("color: #d98a00;")
        self.simple_custom_label.setVisible(False)
        layout.addWidget(self.simple_custom_label)
        layout.addStretch(1)
        return page

    def _build_expert_page(self) -> QWidget:
        content = QWidget(self.content_stack)
        content.setMinimumWidth(0)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 4, 0, 4)
        content_layout.setSpacing(8)

        range_box = QGroupBox(self.tr("范围"), content)
        rf = QFormLayout(range_box)
        _setup_form(rf)
        self.start_frame_spin = _spin(range_box, 1, 1_000_000)
        self.end_frame_spin = _spin(range_box, 1, 1_000_000)
        rf.addRow(self.tr("起始帧"), self.start_frame_spin)
        rf.addRow(self.tr("结束帧"), self.end_frame_spin)
        self.roi_label = QLabel(self.tr("整帧"), range_box)
        self.roi_label.setWordWrap(True)
        self.roi_label.setMinimumWidth(0)
        self.roi_button = _expanding_button(QPushButton(self.tr("框选分析区域"), range_box))
        self.roi_clear_button = _expanding_button(QPushButton(self.tr("清除"), range_box))
        rf.addRow(self.tr("分析 ROI"), self.roi_label)
        roi_btn_row = QHBoxLayout()
        roi_btn_row.setContentsMargins(0, 0, 0, 0)
        roi_btn_row.setSpacing(4)
        roi_btn_row.addWidget(self.roi_button, 1)
        roi_btn_row.addWidget(self.roi_clear_button, 1)
        rf.addRow("", roi_btn_row)
        content_layout.addWidget(range_box)

        det_box = QGroupBox(self.tr("检测"), content)
        df = QFormLayout(det_box)
        _setup_form(df)
        self.mode_combo = QComboBox(det_box)
        self.mode_combo.setMinimumWidth(64)
        for label, value in (
            (self.tr("阈值"), DetectionMode.THRESHOLD.value),
            (self.tr("大津 Otsu"), DetectionMode.OTSU.value),
            (self.tr("自适应"), DetectionMode.ADAPTIVE.value),
            (self.tr("梯度（兼容旧版）"), DetectionMode.GRADIENT.value),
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
        self.derivative_combo.setMinimumWidth(64)
        self.derivative_combo.addItem(self.tr("一阶"), 1)
        self.derivative_combo.addItem(self.tr("二阶"), 2)
        df.addRow(self.tr("Sobel 核"), self.sobel_kernel_spin)
        df.addRow(self.tr("Sobel 阈值"), self.sobel_threshold_spin)
        df.addRow(self.tr("导数阶"), self.derivative_combo)
        content_layout.addWidget(det_box)

        track_box = QGroupBox(self.tr("跟踪"), content)
        tf = QFormLayout(track_box)
        _setup_form(tf)
        self.search_radius_spin = _dspin(track_box, 0.01, 1e6, 2, 1.0)
        self.max_missing_spin = _spin(track_box, 0, 1_000_000)
        self.min_confirm_spin = _spin(track_box, 1, 1000)
        self.prediction_combo = QComboBox(track_box)
        self.prediction_combo.setMinimumWidth(64)
        self.prediction_combo.addItem(self.tr("恒速"), "constant_velocity")
        self.prediction_combo.addItem(self.tr("无预测"), "none")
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
        return content

    # ----- wiring --------------------------------------------------------
    def _connect_analysis_controls(self) -> None:
        widgets = [self.mode_combo, self.prediction_combo, self.derivative_combo]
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

        # Simple mode controls
        for combo in (self.simple_polarity_combo, self.simple_motion_combo):
            combo.currentIndexChanged.connect(self._on_simple_control_changed)
        for spin in (self.simple_diameter_min_spin, self.simple_diameter_max_spin):
            spin.valueChanged.connect(self._on_simple_control_changed)
        self.simple_sensitivity_slider.valueChanged.connect(self._on_simple_control_changed)
        for check in (
            self.simple_uneven_check,
            self.simple_denoise_check,
            self.simple_split_check,
            self.simple_blink_check,
        ):
            check.toggled.connect(self._on_simple_control_changed)

    def _on_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.sig_error.emit(message)

    def _on_calibration_changed(self, calibration) -> None:
        self.display_panel.set_calibration(calibration)

    def _on_autotune_clicked(self) -> None:
        self.clear_preset_selection()
        self.sig_autotune_requested.emit()

    # ----- panel mode & smart controls ----------------------------------
    def panel_mode(self) -> str:
        return self._panel_mode

    def set_panel_mode(self, mode: str, *, emit: bool = False) -> None:
        mode = "expert" if str(mode) == "expert" else "simple"
        self._panel_mode = mode
        self._loading = True
        try:
            self.mode_simple_button.setChecked(mode == "simple")
            self.mode_expert_button.setChecked(mode == "expert")
            self.content_stack.setCurrentIndex(0 if mode == "simple" else 1)
            self.content_stack.currentWidget().updateGeometry()
        finally:
            self._loading = False
        if emit:
            self.sig_panel_mode_changed.emit(mode)

    def set_autotune_running(self, running: bool) -> None:
        self._autotune_running = bool(running)
        self.autotune_button.setEnabled(not running and not self._analysis_running and self._smart_available)
        self.sample_pick_button.setEnabled(not running and not self._analysis_running and self._smart_available)
        self.content_stack.setEnabled(not running and not self._analysis_running)
        self.start_button.setEnabled(not running and not self._analysis_running)

    def set_autotune_undo_available(self, available: bool) -> None:
        self.undo_autotune_button.setEnabled(bool(available) and not self._autotune_running)

    def set_sample_pick_checked(self, checked: bool) -> None:
        self.sample_pick_button.blockSignals(True)
        self.sample_pick_button.setChecked(bool(checked))
        self.sample_pick_button.blockSignals(False)

    def set_smart_available(self, available: bool) -> None:
        self._smart_available = bool(available)
        can_run = self._smart_available and not self._autotune_running and not self._analysis_running
        self.autotune_button.setEnabled(can_run)
        self.sample_pick_button.setEnabled(can_run)

    def set_autotune_result(self, result: AutoTuneResult | None) -> None:
        if result is None:
            self.clear_autotune_result()
            return
        self._has_autotune_result = True
        self._autotune_semantic = result.semantic
        self._last_profile = result.profile
        self.clear_preset_selection()
        self.set_params(result.params)
        # Re-apply exact semantic widgets from autotune result
        self._loading = True
        try:
            self._set_simple_widgets(result.semantic, is_custom=False)
        finally:
            self._loading = False
        self.set_diagnostic_hints(list(result.hints or ()))

    def clear_autotune_result(self) -> None:
        self._has_autotune_result = False
        self._autotune_semantic = None
        self.set_diagnostic_hints([])

    def _build_semantic(self) -> SemanticAnalysisConfig:
        dmin = float(self.simple_diameter_min_spin.value())
        dmax = float(self.simple_diameter_max_spin.value())
        if dmax <= dmin:
            dmax = dmin + 1.0
        return SemanticAnalysisConfig(
            polarity=str(self.simple_polarity_combo.currentData() or "auto"),
            diameter_min_px=dmin,
            diameter_max_px=dmax,
            sensitivity=float(self.simple_sensitivity_slider.value()),
            uneven_lighting=bool(self.simple_uneven_check.isChecked()),
            denoise=bool(self.simple_denoise_check.isChecked()),
            split_touching=bool(self.simple_split_check.isChecked()),
            motion_profile=str(self.simple_motion_combo.currentData() or "medium"),
            allow_blinking=bool(self.simple_blink_check.isChecked()),
        )

    def _set_simple_widgets(self, semantic: SemanticAnalysisConfig, *, is_custom: bool = False) -> None:
        self._loading = True
        try:
            idx = self.simple_polarity_combo.findData(semantic.polarity)
            self.simple_polarity_combo.setCurrentIndex(max(0, idx))
            self.simple_diameter_min_spin.setValue(float(semantic.diameter_min_px))
            self.simple_diameter_max_spin.setValue(
                max(float(semantic.diameter_min_px) + 0.5, float(semantic.diameter_max_px))
            )
            self.simple_sensitivity_slider.setValue(int(round(max(0.0, min(100.0, float(semantic.sensitivity))))))
            self.simple_uneven_check.setChecked(bool(semantic.uneven_lighting))
            self.simple_denoise_check.setChecked(bool(semantic.denoise))
            self.simple_split_check.setChecked(bool(semantic.split_touching))
            idx = self.simple_motion_combo.findData(semantic.motion_profile)
            self.simple_motion_combo.setCurrentIndex(max(0, idx))
            self.simple_blink_check.setChecked(bool(semantic.allow_blinking))
            self._update_sensitivity_label(int(self.simple_sensitivity_slider.value()))
            self.simple_custom_label.setVisible(bool(is_custom))
        finally:
            self._loading = False

    def _update_sensitivity_label(self, value: int) -> None:
        if value < 30:
            desc = self.tr("低 · 严格")
        elif value <= 70:
            desc = self.tr("中 · 平衡")
        else:
            desc = self.tr("高 · 灵敏")
        self.simple_sensitivity_label.setText(f"{value}（{desc}）")

    def _on_simple_control_changed(self, *_args) -> None:
        if self._loading:
            return
        # Keep diameter bounds ordered
        dmin = float(self.simple_diameter_min_spin.value())
        dmax = float(self.simple_diameter_max_spin.value())
        if dmax <= dmin:
            self._loading = True
            try:
                sender = self.sender()
                if sender is self.simple_diameter_min_spin:
                    self.simple_diameter_max_spin.setValue(min(1000.0, dmin + 1.0))
                else:
                    self.simple_diameter_min_spin.setValue(max(1.0, dmax - 1.0))
            finally:
                self._loading = False
        self._update_sensitivity_label(int(self.simple_sensitivity_slider.value()))
        semantic = self._build_semantic()
        try:
            params = compile_semantic_to_params(semantic, profile=self._last_profile, base_params=self._params)
        except Exception as exc:
            self.set_validation_error(str(exc))
            return
        self._has_autotune_result = False
        self._autotune_semantic = None
        self.clear_preset_selection()
        self._params = params
        self._sync_expert_from_params(params)
        self.error_label.setText("")
        self.start_button.setEnabled(not self._autotune_running and not self._analysis_running)
        self.set_diagnostic_hints([])
        self.sig_params_changed.emit(params.model_copy(deep=True))

    # ----- diagnostics ---------------------------------------------------
    def set_diagnostic_hints(self, hints) -> None:
        while self.diagnosis_layout.count():
            item = self.diagnosis_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        cleaned: list[DiagnosticHint] = []
        for hint in hints or ():
            if isinstance(hint, DiagnosticHint):
                cleaned.append(hint)
        self._diagnosis_hints = cleaned
        if not cleaned:
            self.diagnosis_container.setVisible(False)
            return
        for hint in cleaned:
            frame = QFrame(self.diagnosis_container)
            frame.setStyleSheet("QFrame { border: 1px solid rgba(255,180,0,0.55); border-radius: 4px; }")
            row = QHBoxLayout(frame)
            row.setContentsMargins(6, 4, 6, 4)
            label = QLabel(hint.message, frame)
            label.setWordWrap(True)
            colors = {"warning": "#e08a00", "error": "#d64545", "info": "#2f80ed"}
            label.setStyleSheet(f"color: {colors.get(hint.severity, '#888')}; border: none;")
            row.addWidget(label, 1)
            if hint.action_label and hint.suggested_params is not None:
                btn = QPushButton(hint.action_label, frame)
                btn.setToolTip(self.tr("点击应用系统根据当前画面给出的修复参数"))
                btn.clicked.connect(
                    lambda checked=False, p=hint.suggested_params, text=hint.action_label: self._apply_diagnostic_fix(
                        p, text
                    )
                )
                row.addWidget(btn)
            self.diagnosis_layout.addWidget(frame)
        self.diagnosis_container.setVisible(True)

    def diagnostic_hints(self) -> list[DiagnosticHint]:
        return list(self._diagnosis_hints)

    def _apply_diagnostic_fix(self, params: AnalysisParams, action_label: str) -> None:
        if self._loading or self._analysis_running or self._autotune_running:
            return
        incoming = params.model_copy(deep=True)
        try:
            normalized = incoming.model_copy(update={"roi": self._params.roi, "frame_range": self._params.frame_range})
            self._sync_panels_and_emit(normalized)
        except Exception as exc:
            self.set_validation_error(str(exc))
            return
        self.error_label.setText("")
        self.clear_preset_selection()
        self.set_diagnostic_hints([])
        self.sig_toast.emit("info", self.tr("已应用诊断修复：{label}").format(label=action_label))

    def _sync_panels_and_emit(self, params: AnalysisParams) -> None:
        self._params = params.model_copy(deep=True)
        self._sync_expert_from_params(self._params)
        semantic, is_custom = extract_semantic_from_params(self._params)
        self._set_simple_widgets(semantic, is_custom=is_custom)
        self.sig_params_changed.emit(self._params.model_copy(deep=True))

    # ----- context / setters ---------------------------------------------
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

    def _sync_expert_from_params(self, params: AnalysisParams) -> None:
        self._loading = True
        try:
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
            self._update_mode_widgets()
        finally:
            self._loading = False

    def _sync_simple_from_params(self, params: AnalysisParams) -> None:
        semantic, is_custom = extract_semantic_from_params(params)
        self._set_simple_widgets(semantic, is_custom=is_custom)

    def set_params(
        self,
        params: AnalysisParams,
        *,
        frame_range: FrameRange | None = None,
        analysis_roi: ROI | None = None,
    ) -> None:
        self._loading = True
        try:
            self._params = params.model_copy(deep=True)
            self._sync_expert_from_params(self._params)
            if self._has_autotune_result and self._autotune_semantic is not None:
                self._set_simple_widgets(self._autotune_semantic, is_custom=False)
            else:
                semantic, is_custom = extract_semantic_from_params(self._params)
                self._set_simple_widgets(semantic, is_custom=is_custom)
            if frame_range is not None:
                self.set_frame_range(frame_range)
            if analysis_roi is not None:
                self.set_analysis_roi(analysis_roi)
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
        self.simple_content.setEnabled(not running)
        self.autotune_button.setEnabled(not running and not self._autotune_running and self._smart_available)
        self.sample_pick_button.setEnabled(not running and not self._autotune_running and self._smart_available)
        self.start_preset_enabled(not running)
        self.start_button.setVisible(not running)
        self.cancel_button.setVisible(running)
        self.start_button.setText(self.tr("分析中…") if running else self.tr("开始分析"))
        if not running:
            self.content_stack.setEnabled(not self._autotune_running)

    def start_preset_enabled(self, enabled: bool) -> None:
        for w in (
            self.preset_combo,
            self.save_preset_button,
            self.delete_preset_button,
        ):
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
        clahe = (
            float(self.clahe_spin.value())
            if self.apply_hist_eq_check.isChecked() and self.clahe_spin.value() > 0
            else None
        )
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
        base_tracking = self._params.tracking
        prediction = str(self.prediction_combo.currentData() or "constant_velocity")
        tracking = TrackingParams(
            search_radius_px=float(self.search_radius_spin.value()),
            max_missing_frames=int(self.max_missing_spin.value()),
            min_confirm_frames=int(self.min_confirm_spin.value()),
            prediction=prediction,
            process_noise=float(self.process_noise_spin.value()),
            measurement_noise=float(self.measurement_noise_spin.value()),
            adaptive_gate=base_tracking.adaptive_gate and prediction == "constant_velocity",
            appearance_weight=base_tracking.appearance_weight,
            stitch_tracklets=base_tracking.stitch_tracklets,
            stitch_max_gap_frames=base_tracking.stitch_max_gap_frames,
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
        self._has_autotune_result = False
        self._autotune_semantic = None
        self._sync_simple_from_params(params)
        self.clear_preset_selection()
        self.set_diagnostic_hints([])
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
                self.preset_combo.blockSignals(True)
                self.preset_combo.setCurrentIndex(idx)
                self.preset_combo.blockSignals(False)
            else:
                self.preset_combo.blockSignals(True)
                self.preset_combo.setCurrentIndex(-1)
                self.preset_combo.blockSignals(False)
        else:
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(-1)
            self.preset_combo.blockSignals(False)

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
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(idx if idx >= 0 else -1)
            self.preset_combo.blockSignals(False)
        else:
            self.clear_preset_selection()

    def clear_preset_selection(self) -> None:
        """Switch the preset combo to the unselected 'custom parameters' state."""
        self._current_preset_slug = None
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(-1)
        self.preset_combo.blockSignals(False)

    def _slug_for_name(self, name: str) -> str:
        base = "".join(ch.lower() if ch.isascii() and ch.isalnum() else "-" for ch in name).strip("-")
        if not base:
            base = "preset"
        existing = {info.slug for info in self._presets}
        slug = base
        counter = 2
        while slug in existing:
            slug = f"{base}-{counter}"
            counter += 1
        return slug

    def _user_preset_slug_for_name(self, name: str) -> str | None:
        for info in self._presets:
            if info.builtin:
                continue
            try:
                existing = load_preset(info.path)
            except Exception:
                continue
            if existing.name == name:
                return info.slug
        return None

    def _confirm_overwrite_preset_dialog(self, name: str) -> bool:
        handler = self.confirm_overwrite_preset
        if handler is not None:
            return bool(handler(name))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("覆盖预设"))
        box.setText(self.tr("预设「{name}」已存在，是否覆盖？").format(name=name))
        overwrite_button = box.addButton(self.tr("覆盖"), QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton(self.tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() == overwrite_button

    def _confirm_delete_preset_dialog(self, name: str) -> bool:
        handler = self.confirm_delete_preset
        if handler is not None:
            return bool(handler(name))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(self.tr("删除预设"))
        box.setText(self.tr("确定要删除预设「{name}」吗？此操作不可撤销。").format(name=name))
        delete_button = box.addButton(self.tr("删除"), QMessageBox.ButtonRole.DestructiveRole)
        cancel_button = box.addButton(self.tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() == delete_button

    def save_preset_as(self, name: str, description: str = "") -> bool:
        name = name.strip()
        if not name:
            self.error_label.setText(self.tr("预设名称不能为空"))
            return False
        existing_slug = self._user_preset_slug_for_name(name)
        if existing_slug is not None and not self._confirm_overwrite_preset_dialog(name):
            return False
        try:
            slug = existing_slug if existing_slug is not None else self._slug_for_name(name)
            preset = Preset(
                name=name,
                description=description,
                analysis=self._build_params(),
                display=self.display_panel.display(),
            )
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
        from qtracker.ui.dialogs import SavePresetDialog

        dialog = SavePresetDialog(self)
        if not dialog.exec():
            return
        name, description = dialog.values()
        if not name:
            return
        self.save_preset_as(name, description)

    def delete_current_preset(self) -> bool:
        slug = self._current_preset_slug
        info = next((i for i in self._presets if i.slug == slug), None)
        if info is None:
            self.sig_toast.emit("warning", self.tr("请先选择预设"))
            return False
        if info.builtin:
            self.sig_toast.emit("warning", self.tr("内置预设不可删除"))
            return False
        if not self._confirm_delete_preset_dialog(info.name):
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
