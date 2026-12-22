"""Tests that mouse wheel scrolling over parameter controls scrolls the panel instead of editing values."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication

from qtracker.ui.panels.parameter_panel import ParameterPanel


def _wheel(widget, angle_y: int, modifiers=Qt.KeyboardModifier.NoModifier):
    pos = QPointF(widget.rect().center())
    global_pos = QPointF(widget.mapToGlobal(widget.rect().center()))
    event = QWheelEvent(
        pos,
        global_pos,
        QPoint(0, 0),
        QPoint(0, angle_y),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_wheel_over_number_and_combo_scrolls_panel_without_changing_values(qapp, qtbot, tmp_path):
    panel = ParameterPanel(presets_dir=tmp_path / "presets", bundled_presets_dir=tmp_path / "bundled")
    qtbot.addWidget(panel)
    panel.resize(340, 360)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()
    scrollbar = panel._simple_scroll.verticalScrollBar()
    assert scrollbar.maximum() > 0
    scrollbar.setValue(0)

    spin = panel.simple_diameter_min_spin
    spin.setValue(6.0)
    spin.setFocus()
    _wheel(spin, -120)
    qapp.processEvents()
    assert spin.value() == 6.0
    assert scrollbar.value() > 0

    # Ctrl+wheel intentionally adjusts the hovered numeric field without scrolling.
    scroll_before = scrollbar.value()
    _wheel(spin, 120, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert spin.value() != 6.0
    assert scrollbar.value() == scroll_before

    # Combo boxes also ignore plain wheel and let the panel scroll.
    combo = panel.simple_polarity_combo
    combo.setCurrentIndex(0)
    scrollbar.setValue(0)
    _wheel(combo, -120)
    qapp.processEvents()
    assert combo.currentIndex() == 0
    assert scrollbar.value() > 0

    # Slider inside the panel follows the same rule.
    slider = panel.simple_sensitivity_slider
    slider.setValue(50)
    scrollbar.setValue(0)
    _wheel(slider, -120)
    qapp.processEvents()
    assert slider.value() == 50
    assert scrollbar.value() > 0

    # Without a surrounding scroll area (e.g. calibration tab), plain wheel is swallowed
    # rather than silently changing a value; Ctrl+wheel still works.
    from qtracker.ui.panels.calibration_panel import CalibrationPanel

    calib = CalibrationPanel()
    qtbot.addWidget(calib)
    calib.calibrated_check.setChecked(True)
    calib.px_per_um_spin.setValue(2.0)
    _wheel(calib.px_per_um_spin, 120)
    qapp.processEvents()
    assert calib.px_per_um_spin.value() == 2.0
    _wheel(calib.px_per_um_spin, 120, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert calib.px_per_um_spin.value() != 2.0
