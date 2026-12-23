"""Display settings panel bound to core DisplaySettings."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFontComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from qtracker.core.models import Calibration
from qtracker.core.params import DisplaySettings
from qtracker.ui.widgets.color_list_editor import ColorListEditor, GradientEditorDialog
from qtracker.ui.widgets.flow_layout import FlowLayout
from qtracker.ui.widgets.wheel_guard import install_wheel_guard


def _setup_form(form: QFormLayout) -> None:
    form.setContentsMargins(6, 5, 6, 5)
    form.setHorizontalSpacing(8)
    form.setVerticalSpacing(5)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)


def _flow_row(parent: QWidget, *widgets: QWidget, hspacing: int = 6, vspacing: int = 4) -> QWidget:
    row = QWidget(parent)
    flow = FlowLayout(row, hspacing=hspacing, vspacing=vspacing)
    for widget in widgets:
        flow.addWidget(widget)
    return row


def _font_combo(parent) -> QFontComboBox:
    combo = QFontComboBox(parent)
    combo.setEditable(False)
    combo.setMinimumWidth(64)
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    # QFontComboBox uses a read-only model; index -1 represents the system default.
    combo.setCurrentIndex(-1)
    combo.setProperty("_qtracker_font_family", "")
    return combo


def _set_font_combo(combo: QFontComboBox, family: str) -> None:
    if not family:
        combo.setCurrentIndex(-1)
        combo.setProperty("_qtracker_font_family", "")
        return
    idx = combo.findText(family)
    if idx >= 0:
        combo.setCurrentIndex(idx)
        combo.setProperty("_qtracker_font_family", family)
        return
    # Missing/not-installed family: keep the configured family name so editing
    # other display fields does not silently replace it with the default font.
    combo.setCurrentIndex(-1)
    combo.setProperty("_qtracker_font_family", family)
    combo.setCurrentFont(QFont(family))


class DisplayPanel(QWidget):
    sig_display_changed = Signal(object)
    sig_error = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._loading = False
        self._display = DisplaySettings()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget(scroll)
        content.setMinimumWidth(0)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)
        outer.addWidget(scroll)

        switches = QGroupBox(self.tr("显示开关"), content)
        sw = QVBoxLayout(switches)
        sw.setContentsMargins(6, 5, 6, 5)
        sw.setSpacing(0)
        self.show_particles_check = QCheckBox(self.tr("显示粒子"), switches)
        self.show_marks_check = QCheckBox(self.tr("显示编号"), switches)
        self.show_trajectories_check = QCheckBox(self.tr("显示轨迹"), switches)
        self.show_frame_label_check = QCheckBox(self.tr("显示帧号"), switches)
        self.show_scale_bar_check = QCheckBox(self.tr("显示比例尺"), switches)
        switch_flow = FlowLayout(hspacing=8, vspacing=4)
        for cb in (
            self.show_particles_check,
            self.show_marks_check,
            self.show_trajectories_check,
            self.show_frame_label_check,
            self.show_scale_bar_check,
        ):
            switch_flow.addWidget(cb)
        sw.addLayout(switch_flow)
        layout.addWidget(switches)

        particle_box = QGroupBox(self.tr("粒子"), content)
        pf = QFormLayout(particle_box)
        _setup_form(pf)
        self.particle_colors_editor = ColorListEditor(["#00FF00"], particle_box)
        pf.addRow(self.tr("颜色"), self.particle_colors_editor)
        self.particle_size_spin = QDoubleSpinBox(particle_box)
        self.particle_size_spin.setRange(0.1, 100.0)
        self.particle_size_spin.setDecimals(2)
        pf.addRow(self.tr("大小 (px)"), self.particle_size_spin)
        layout.addWidget(particle_box)

        mark_box = QGroupBox(self.tr("编号"), content)
        mf = QFormLayout(mark_box)
        _setup_form(mf)
        self.mark_colors_editor = ColorListEditor(["#FF0000"], mark_box)
        self.same_mark_color_check = QCheckBox(self.tr("与粒子同色"), mark_box)
        mark_color_row = _flow_row(mark_box, self.mark_colors_editor, self.same_mark_color_check)
        mf.addRow(self.tr("颜色"), mark_color_row)
        self.mark_size_spin = QDoubleSpinBox(mark_box)
        self.mark_size_spin.setRange(0.1, 200.0)
        self.mark_size_spin.setDecimals(2)
        mf.addRow(self.tr("字号 (pt)"), self.mark_size_spin)
        self.mark_font_combo = _font_combo(mark_box)
        mf.addRow(self.tr("字体"), self.mark_font_combo)
        layout.addWidget(mark_box)

        traj_box = QGroupBox(self.tr("轨迹"), content)
        tf = QFormLayout(traj_box)
        _setup_form(tf)
        self.trajectory_colors_editor = ColorListEditor(["#0000FF"], traj_box)
        self.same_trajectory_color_check = QCheckBox(self.tr("与粒子同色"), traj_box)
        traj_color_row = _flow_row(traj_box, self.trajectory_colors_editor, self.same_trajectory_color_check)
        tf.addRow(self.tr("颜色"), traj_color_row)
        self.trajectory_width_spin = QDoubleSpinBox(traj_box)
        self.trajectory_width_spin.setRange(0.1, 50.0)
        self.trajectory_width_spin.setDecimals(2)
        self.color_with_speed_check = QCheckBox(self.tr("随速度着色"), traj_box)
        traj_width_row = _flow_row(traj_box, self.trajectory_width_spin, self.color_with_speed_check)
        tf.addRow(self.tr("线宽 (px)"), traj_width_row)
        self.gradient_button = QPushButton(self.tr("编辑速度渐变…"), traj_box)
        self.gradient_button.setMinimumWidth(64)
        self.gradient_button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.gradient_label = QLabel("", traj_box)
        self.gradient_label.setWordWrap(False)
        self.gradient_label.setMinimumHeight(14)
        self.gradient_label.setMaximumHeight(16)
        self.gradient_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        gradient_row = QWidget(traj_box)
        gradient_layout = QHBoxLayout(gradient_row)
        gradient_layout.setContentsMargins(0, 0, 0, 0)
        gradient_layout.setSpacing(6)
        gradient_layout.addWidget(self.gradient_button)
        gradient_layout.addWidget(self.gradient_label, 1)
        tf.addRow(self.tr("渐变"), gradient_row)
        self.min_speed_spin = QDoubleSpinBox(traj_box)
        self.min_speed_spin.setRange(-1e9, 1e9)
        self.min_speed_spin.setDecimals(3)
        self.max_speed_spin = QDoubleSpinBox(traj_box)
        self.max_speed_spin.setRange(-1e9, 1e9)
        self.max_speed_spin.setDecimals(3)
        self.min_speed_spin.setMinimumWidth(44)
        self.max_speed_spin.setMinimumWidth(44)
        self.min_speed_spin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.max_speed_spin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.speed_unit_label = QLabel("px/s", traj_box)
        speed_row = QWidget(traj_box)
        speed_layout = QHBoxLayout(speed_row)
        speed_layout.setContentsMargins(0, 0, 0, 0)
        speed_layout.setSpacing(4)
        speed_layout.addWidget(QLabel(self.tr("速度"), speed_row))
        speed_layout.addWidget(self.min_speed_spin, 1)
        speed_layout.addWidget(QLabel("~", speed_row))
        speed_layout.addWidget(self.max_speed_spin, 1)
        speed_layout.addWidget(self.speed_unit_label)
        speed_row.setToolTip(self.tr("速度范围：下限 ~ 上限"))
        tf.addRow(speed_row)
        self.trail_mode_combo = QComboBox(traj_box)
        self.trail_mode_combo.addItem(self.tr("最近 N 帧"), "last_n_frames")
        self.trail_mode_combo.addItem(self.tr("全部历史"), "all")
        tf.addRow(self.tr("轨迹回溯"), self.trail_mode_combo)
        self.trail_n_spin = QSpinBox(traj_box)
        self.trail_n_spin.setRange(1, 100000)
        tf.addRow(self.tr("回溯帧数"), self.trail_n_spin)
        layout.addWidget(traj_box)

        frame_box = QGroupBox(self.tr("帧号"), content)
        ff = QFormLayout(frame_box)
        _setup_form(ff)
        self.frame_label_colors_editor = ColorListEditor(["#0000FF"], frame_box)
        ff.addRow(self.tr("颜色"), self.frame_label_colors_editor)
        self.frame_label_size_spin = QDoubleSpinBox(frame_box)
        self.frame_label_size_spin.setRange(0.1, 200.0)
        self.frame_label_size_spin.setDecimals(2)
        ff.addRow(self.tr("字号 (pt)"), self.frame_label_size_spin)
        self.frame_label_font_combo = _font_combo(frame_box)
        ff.addRow(self.tr("字体"), self.frame_label_font_combo)
        self.frame_label_pos_combo = QComboBox(frame_box)
        for label, value in (
            (self.tr("左上"), "left_top"),
            (self.tr("左下"), "left_bottom"),
            (self.tr("右上"), "right_top"),
            (self.tr("右下"), "right_bottom"),
        ):
            self.frame_label_pos_combo.addItem(label, value)
        ff.addRow(self.tr("位置"), self.frame_label_pos_combo)
        layout.addWidget(frame_box)

        scale_box = QGroupBox(self.tr("比例尺"), content)
        sf = QFormLayout(scale_box)
        _setup_form(sf)
        self.scale_bar_color_editor = ColorListEditor(["#FFFFFF"], scale_box, maximum=1)
        sf.addRow(self.tr("颜色"), self.scale_bar_color_editor)
        self.scale_bar_font_size_spin = QDoubleSpinBox(scale_box)
        self.scale_bar_font_size_spin.setRange(0.1, 100.0)
        sf.addRow(self.tr("字号 (pt)"), self.scale_bar_font_size_spin)
        layout.addWidget(scale_box)
        layout.addStretch(1)
        for spin in (
            self.particle_size_spin,
            self.mark_size_spin,
            self.trajectory_width_spin,
            self.trail_n_spin,
            self.frame_label_size_spin,
            self.scale_bar_font_size_spin,
        ):
            spin.setMinimumWidth(64)
        for combo in (
            self.mark_font_combo,
            self.trail_mode_combo,
            self.frame_label_font_combo,
            self.frame_label_pos_combo,
        ):
            combo.setMinimumWidth(64)
        scroll.setWidget(content)

        self._controls = [
            self.show_particles_check,
            self.show_marks_check,
            self.show_trajectories_check,
            self.show_frame_label_check,
            self.show_scale_bar_check,
            self.same_mark_color_check,
            self.same_trajectory_color_check,
            self.color_with_speed_check,
        ]
        for cb in self._controls:
            cb.toggled.connect(self._on_change)
        for editor in (
            self.particle_colors_editor,
            self.mark_colors_editor,
            self.trajectory_colors_editor,
            self.frame_label_colors_editor,
            self.scale_bar_color_editor,
        ):
            editor.changed.connect(lambda _c: self._on_change())
        for spin in (
            self.particle_size_spin,
            self.mark_size_spin,
            self.trajectory_width_spin,
            self.min_speed_spin,
            self.max_speed_spin,
            self.frame_label_size_spin,
            self.scale_bar_font_size_spin,
        ):
            spin.valueChanged.connect(self._on_change)
        for combo in (
            self.mark_font_combo,
            self.frame_label_font_combo,
            self.frame_label_pos_combo,
            self.trail_mode_combo,
        ):
            combo.currentIndexChanged.connect(self._on_change)
        self.trail_n_spin.valueChanged.connect(self._on_change)
        self.gradient_button.clicked.connect(self._edit_gradient)
        self.set_display(self._display)
        self._wheel_guard = install_wheel_guard(self)

    def display(self) -> DisplaySettings:
        return self._display.model_copy(deep=True)

    def set_calibration(self, calibration: Calibration) -> None:
        unit = "µm/s" if calibration.px_per_um else "px/s"
        self.speed_unit_label.setText(unit)
        self._display = self._display.model_copy(
            update={"speed_units": "um" if calibration.px_per_um else "px"}
        )

    def set_display(self, display: DisplaySettings) -> None:
        self._loading = True
        try:
            self._display = display.model_copy(deep=True)
            self.show_particles_check.setChecked(display.show_particles)
            self.show_marks_check.setChecked(display.show_marks)
            self.show_trajectories_check.setChecked(display.show_trajectories)
            self.show_frame_label_check.setChecked(display.show_frame_label)
            self.show_scale_bar_check.setChecked(display.show_scale_bar)
            self.particle_colors_editor.set_colors(display.particle_colors)
            self.particle_size_spin.setValue(float(display.particle_size_px))
            self.mark_colors_editor.set_colors(display.mark_colors)
            self.same_mark_color_check.setChecked(display.same_mark_color_with_particle)
            self.mark_size_spin.setValue(float(display.mark_size_pt))
            _set_font_combo(self.mark_font_combo, display.mark_font)
            self.trajectory_colors_editor.set_colors(display.trajectory_colors)
            self.same_trajectory_color_check.setChecked(display.same_trajectory_color_with_particle)
            self.trajectory_width_spin.setValue(float(display.trajectory_width_px))
            self.color_with_speed_check.setChecked(display.trajectory_color_with_speed)
            self.min_speed_spin.setValue(float(display.min_color_speed))
            self.max_speed_spin.setValue(float(display.max_color_speed))
            idx = self.trail_mode_combo.findData(display.trail_mode)
            self.trail_mode_combo.setCurrentIndex(max(0, idx))
            self.trail_n_spin.setValue(int(display.trail_n_frames))
            self.frame_label_colors_editor.set_colors(display.frame_label_colors)
            self.frame_label_size_spin.setValue(float(display.frame_label_size_pt))
            _set_font_combo(self.frame_label_font_combo, display.frame_label_font)
            idx = self.frame_label_pos_combo.findData(display.frame_label_pos)
            self.frame_label_pos_combo.setCurrentIndex(max(0, idx))
            self.scale_bar_color_editor.set_colors([display.scale_bar_color])
            self.scale_bar_font_size_spin.setValue(float(display.scale_bar_font_size_pt))
            self._update_gradient_preview(display.speed_gradient)
            self._update_enabled()
        finally:
            self._loading = False

    def _update_enabled(self) -> None:
        self.mark_colors_editor.setEnabled(not self.same_mark_color_check.isChecked())
        self.trajectory_colors_editor.setEnabled(
            not self.same_trajectory_color_check.isChecked() and not self.color_with_speed_check.isChecked()
        )
        self.gradient_button.setEnabled(self.color_with_speed_check.isChecked())
        self.min_speed_spin.setEnabled(self.color_with_speed_check.isChecked())
        self.max_speed_spin.setEnabled(self.color_with_speed_check.isChecked())
        last_n = self.trail_mode_combo.currentData() == "last_n_frames"
        self.trail_n_spin.setEnabled(last_n)

    def _update_gradient_preview(self, stops) -> None:
        ordered = sorted(stops, key=lambda s: s.pos)
        text = " → ".join(f"{s.pos:g}:{s.color}" for s in ordered)
        self.gradient_label.setToolTip(text)
        if not ordered:
            self.gradient_label.setStyleSheet("")
            return
        stops_css = ", ".join(f"stop:{s.pos:g} {s.color}" for s in ordered)
        self.gradient_label.setStyleSheet(
            "QLabel { border: 1px solid #888; border-radius: 2px; "
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:0, {stops_css}); }}"
        )

    def _edit_gradient(self) -> None:
        dialog = GradientEditorDialog(self._display.speed_gradient, self)
        if dialog.exec():
            stops = dialog.stops()
            try:
                updated = self._display.model_copy(update={"speed_gradient": stops})
                self._display = updated
                self._update_gradient_preview(stops)
                self.sig_display_changed.emit(updated.model_copy(deep=True))
            except Exception as exc:
                self.sig_error.emit(str(exc))

    def _on_change(self, *_args) -> None:
        if self._loading:
            return
        self._update_enabled()
        try:
            def font_family(combo: QFontComboBox) -> str:
                if combo.currentIndex() < 0:
                    stored = combo.property("_qtracker_font_family")
                    return str(stored) if stored else ""
                data = combo.currentData()
                if data not in (None, ""):
                    return str(data)
                family = combo.currentFont().family() or combo.currentText()
                return str(family) if family else ""
            display = DisplaySettings(
                schema_version=self._display.schema_version,
                show_particles=self.show_particles_check.isChecked(),
                show_marks=self.show_marks_check.isChecked(),
                show_trajectories=self.show_trajectories_check.isChecked(),
                show_frame_label=self.show_frame_label_check.isChecked(),
                show_scale_bar=self.show_scale_bar_check.isChecked(),
                particle_colors=self.particle_colors_editor.colors(),
                particle_size_px=self.particle_size_spin.value(),
                mark_colors=self.mark_colors_editor.colors(),
                mark_size_pt=self.mark_size_spin.value(),
                mark_font=font_family(self.mark_font_combo),
                same_mark_color_with_particle=self.same_mark_color_check.isChecked(),
                trajectory_colors=self.trajectory_colors_editor.colors(),
                trajectory_width_px=self.trajectory_width_spin.value(),
                same_trajectory_color_with_particle=self.same_trajectory_color_check.isChecked(),
                trajectory_color_with_speed=self.color_with_speed_check.isChecked(),
                speed_gradient=self._display.speed_gradient,
                min_color_speed=self.min_speed_spin.value(),
                max_color_speed=self.max_speed_spin.value(),
                speed_units=self._display.speed_units,
                frame_label_colors=self.frame_label_colors_editor.colors(),
                frame_label_size_pt=self.frame_label_size_spin.value(),
                frame_label_font=font_family(self.frame_label_font_combo),
                frame_label_pos=self.frame_label_pos_combo.currentData() or "left_top",
                scale_bar_color=self.scale_bar_color_editor.colors()[0],
                scale_bar_font_size_pt=self.scale_bar_font_size_spin.value(),
                trail_mode=self.trail_mode_combo.currentData() or "last_n_frames",
                trail_n_frames=self.trail_n_spin.value(),
            )
        except Exception as exc:
            self.sig_error.emit(str(exc))
            return
        self._display = display
        self.sig_display_changed.emit(display.model_copy(deep=True))
