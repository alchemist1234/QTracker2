"""Tests for tidy, non-overflowing right-hand parameter panel layout."""

from __future__ import annotations

from qtracker.ui.panels.parameter_panel import ParameterPanel


def test_parameter_panel_fits_narrow_sidebar_without_horizontal_overflow(qapp, qtbot, tmp_path):
    panel = ParameterPanel(presets_dir=tmp_path / "presets", bundled_presets_dir=tmp_path / "bundled")
    qtbot.addWidget(panel)
    panel.resize(340, 720)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()

    assert panel.minimumSizeHint().width() <= 340
    # Simple mode has no horizontal scroll and fits primary buttons within the sidebar.
    assert panel.content_stack.currentIndex() == 0
    assert panel._simple_scroll.horizontalScrollBar().maximum() == 0
    assert panel.preset_combo.width() >= 120
    for button in (
        panel.autotune_button,
        panel.sample_pick_button,
        panel.undo_autotune_button,
        panel.save_preset_button,
        panel.delete_preset_button,
        panel.import_preset_button,
        panel.export_preset_button,
    ):
        assert button.width() >= button.sizeHint().width()
    # Two-by-two preset action grid aligns each pair.
    assert panel.save_preset_button.width() == panel.delete_preset_button.width()
    assert panel.import_preset_button.width() == panel.export_preset_button.width()
    assert panel.autotune_button.width() >= panel.sample_pick_button.width() * 2

    # Expert mode uses its own scroll area with no horizontal overflow.
    panel.mode_expert_button.click()
    qapp.processEvents()
    assert panel.content_stack.currentIndex() == 1
    assert panel._expert_scroll.horizontalScrollBar().maximum() == 0
    # Simple mode scrollbar range tracks only the simple page (not the taller expert page).
    panel.mode_simple_button.click()
    qapp.processEvents()
    simple_max = panel._simple_scroll.verticalScrollBar().maximum()
    panel.mode_expert_button.click()
    qapp.processEvents()
    expert_max = panel._expert_scroll.verticalScrollBar().maximum()
    assert simple_max < expert_max

    # Display tab and calibration tab also stay within the narrow sidebar.
    for index in (1, 2):
        panel.tabs.setCurrentIndex(index)
        qapp.processEvents()
        assert panel.tabs.currentWidget().minimumSizeHint().width() <= 340
    panel.tabs.setCurrentIndex(0)
