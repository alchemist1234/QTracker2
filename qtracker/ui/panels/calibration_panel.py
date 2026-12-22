"""Calibration panel for spatial scale and FPS override."""

from __future__ import annotations

from fractions import Fraction

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.models import Calibration, VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.ui.widgets.wheel_guard import install_wheel_guard


class CalibrationPanel(QWidget):
    sig_calibration_changed = Signal(object)
    sig_measure_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._loading = False
        self._calibration = Calibration()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(8)
        box = QGroupBox(self.tr("比例尺"), self)
        form = QFormLayout(box)
        self._setup_form(form)
        self.calibrated_check = QCheckBox(self.tr("已设置比例尺"), box)
        form.addRow(self.calibrated_check)
        self.px_per_um_spin = QDoubleSpinBox(box)
        self.px_per_um_spin.setRange(0.0001, 1_000_000.0)
        self.px_per_um_spin.setDecimals(4)
        self.px_per_um_spin.setSuffix(" px/µm")
        self.px_per_um_spin.setValue(1.0)
        self.px_per_um_spin.setMinimumWidth(64)
        form.addRow(self.tr("px/µm"), self.px_per_um_spin)
        self.scale_preview_label = QLabel("", box)
        self.scale_preview_label.setWordWrap(True)
        self.scale_preview_label.setMinimumWidth(0)
        form.addRow(self.scale_preview_label)
        self.measure_button = QPushButton(self.tr("画线测量比例尺"), box)
        self.measure_button.setMinimumWidth(64)
        self.measure_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        form.addRow(self.measure_button)
        layout.addWidget(box)

        fps_box = QGroupBox(self.tr("帧率"), self)
        ff = QFormLayout(fps_box)
        self._setup_form(ff)
        self.fps_label = QLabel("—", fps_box)
        self.fps_label.setWordWrap(True)
        ff.addRow(self.tr("视频帧率"), self.fps_label)
        self.fps_override_check = QCheckBox(self.tr("覆盖帧率"), fps_box)
        ff.addRow(self.fps_override_check)
        self.fps_spin = QDoubleSpinBox(fps_box)
        self.fps_spin.setRange(1.0, 10000.0)
        self.fps_spin.setDecimals(4)
        self.fps_spin.setSuffix(" fps")
        self.fps_spin.setValue(30.0)
        self.fps_spin.setMinimumWidth(64)
        ff.addRow(self.tr("覆盖值"), self.fps_spin)
        layout.addWidget(fps_box)

        info = QGroupBox(self.tr("单位与角度约定"), self)
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(8, 6, 8, 6)
        self.info_label = QLabel(
            self.tr("速度 = 相邻观测位移 / 时间差；角度 0° 指向 +y 方向，顺时针增加。未校准时使用 px / px/s。"),
            info,
        )
        self.info_label.setWordWrap(True)
        self.info_label.setMinimumWidth(0)
        info_layout.addWidget(self.info_label)
        layout.addWidget(info)
        layout.addStretch(1)

        self.calibrated_check.toggled.connect(self._on_change)
        self.px_per_um_spin.valueChanged.connect(self._on_change)
        self.fps_override_check.toggled.connect(self._on_change)
        self.fps_spin.valueChanged.connect(self._on_change)
        self.measure_button.clicked.connect(self.sig_measure_requested)
        self.set_calibration(self._calibration)
        self._wheel_guard = install_wheel_guard(self)

    def calibration(self) -> Calibration:
        return self._calibration

    @staticmethod
    def _setup_form(form: QFormLayout) -> None:
        form.setContentsMargins(8, 6, 8, 6)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    def set_meta(self, meta: VideoMeta | None, timebase: TimeBase | None = None) -> None:
        if meta is None:
            self.fps_label.setText("—")
            return
        fraction_text = f"{meta.fps.numerator}/{meta.fps.denominator}" if meta.fps.denominator != 1 else str(meta.fps)
        effective = timebase.fps if timebase is not None else meta.fps
        text = self.tr("元数据 {frac}（{dec:.4g} fps）").format(frac=fraction_text, dec=float(meta.fps))
        if meta.is_vfr:
            text += self.tr("；检测到可变帧率，时间按时间戳计算（覆盖帧率优先）")
        if timebase is not None and timebase.fps != meta.fps:
            text += self.tr("；当前计时使用 {fps:.4g} fps").format(fps=float(effective))
        self.fps_label.setText(text)

    def set_calibration(self, calibration: Calibration) -> None:
        self._loading = True
        try:
            self._calibration = calibration
            self.calibrated_check.setChecked(calibration.px_per_um is not None)
            if calibration.px_per_um is not None:
                self.px_per_um_spin.setValue(float(calibration.px_per_um))
            self.fps_override_check.setChecked(calibration.fps_override is not None)
            if calibration.fps_override is not None:
                self.fps_spin.setValue(float(calibration.fps_override))
            self._update_state()
        finally:
            self._loading = False

    def _update_state(self) -> None:
        calibrated = self.calibrated_check.isChecked()
        self.px_per_um_spin.setEnabled(calibrated)
        self.fps_spin.setEnabled(self.fps_override_check.isChecked())
        if calibrated:
            scale = self.px_per_um_spin.value()
            self.scale_preview_label.setText(
                self.tr("1 µm = {a:.4g} px；100 px = {b:.4g} µm").format(a=scale, b=100.0 / scale if scale > 0 else 0)
            )
        else:
            self.scale_preview_label.setText(self.tr("未校准，将以像素为单位显示与导出"))

    def _on_change(self, *_args) -> None:
        if self._loading:
            return
        self._update_state()
        try:
            px_per_um = self.px_per_um_spin.value() if self.calibrated_check.isChecked() else None
            fps_override = None
            if self.fps_override_check.isChecked():
                fps_override = Fraction(str(round(self.fps_spin.value(), 6))).limit_denominator(100000)
            calibration = Calibration(
                px_per_um=px_per_um,
                fps_override=fps_override,
                note=self._calibration.note,
            )
        except Exception as exc:
            self.scale_preview_label.setText(str(exc))
            return
        self._calibration = calibration
        self.sig_calibration_changed.emit(calibration)
