"""Tests for tidy, non-overflowing right-hand parameter panel layout."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton

from qtracker.ui.panels.parameter_panel import ParameterPanel


def test_parameter_panel_fits_at_minimum_width_without_overflow(qapp, qtbot, tmp_path):
    try:
        from PySide6.QtGui import QFont, QFontDatabase

        families = []
        try:
            fid = QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
            if fid >= 0:
                families = QFontDatabase.applicationFontFamilies(fid)
        except Exception:
            families = []
        if families:
            qapp.setFont(QFont(families[0], 9))
        panel = ParameterPanel(presets_dir=tmp_path / "presets", bundled_presets_dir=tmp_path / "bundled")
        qtbot.addWidget(panel)
        panel.show()
        qtbot.waitExposed(panel)
        panel.resize(240, 720)
        qapp.processEvents()
        assert panel.width() == 240
        assert panel._simple_scroll.horizontalScrollBar().maximum() == 0
        panel.mode_expert_button.click()
        qapp.processEvents()
        assert panel._expert_scroll.horizontalScrollBar().maximum() == 0
        panel.mode_simple_button.click()
        qapp.processEvents()
        for index in (1, 2):
            panel.tabs.setCurrentIndex(index)
            qapp.processEvents()
            assert panel.tabs.currentWidget().minimumSizeHint().width() <= 240
        panel.tabs.setCurrentIndex(0)
    finally:
        qapp.setFont(QFont())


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
    # Preset import/export UI buttons were removed; save/delete are compact icon buttons
    # placed on the same row as the preset dropdown.
    assert not hasattr(panel, "import_preset_button")
    assert not hasattr(panel, "export_preset_button")
    for button, tooltip in (
        (panel.save_preset_button, "保存预设"),
        (panel.delete_preset_button, "删除预设"),
    ):
        assert isinstance(button, QToolButton)
        assert button.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly
        assert button.iconSize() == QSize(18, 18)
        assert not button.icon().isNull()
        assert button.size().width() == 26 and button.size().height() == 26
        assert button.toolTip() == tooltip
    assert panel.save_preset_button.width() == panel.delete_preset_button.width()
    combo_rect = panel.preset_combo.geometry()
    save_rect = panel.save_preset_button.geometry()
    delete_rect = panel.delete_preset_button.geometry()
    assert abs(save_rect.center().y() - combo_rect.center().y()) <= 2
    assert abs(delete_rect.center().y() - combo_rect.center().y()) <= 2
    assert save_rect.left() > combo_rect.right()
    assert delete_rect.left() > save_rect.right()
    for button in (
        panel.autotune_button,
        panel.sample_pick_button,
        panel.undo_autotune_button,
    ):
        assert button.width() >= button.sizeHint().width()
        assert button.text() in ("智能推荐", "拾取调参", "撤销推荐")
    # Smart actions share one equal-width row.
    rows = [
        b.geometry().center().y() for b in (panel.autotune_button, panel.sample_pick_button, panel.undo_autotune_button)
    ]
    assert max(rows) - min(rows) <= 2
    assert abs(panel.autotune_button.width() - panel.sample_pick_button.width()) <= 1
    assert abs(panel.sample_pick_button.width() - panel.undo_autotune_button.width()) <= 1

    # Start analysis button has a capped width and is centered in its footer row.
    assert panel.start_button.maximumWidth() == 180
    assert panel.start_button.width() <= 180
    assert panel.start_button.width() < panel.analysis_tab.width() - 40

    # Simple mode diameter min/max share one row (no inner px suffixes)
    # so the narrow sidebar never needs a horizontal scrollbar.
    assert panel.simple_diameter_min_spin.suffix() == ""
    assert panel.simple_diameter_max_spin.suffix() == ""
    assert (
        abs(
            panel.simple_diameter_max_spin.geometry().center().y()
            - panel.simple_diameter_min_spin.geometry().center().y()
        )
        <= 2
    )
    # Scene enhancement checkboxes use two columns: two items on the first row.
    assert (
        abs(panel.simple_denoise_check.geometry().center().y() - panel.simple_uneven_check.geometry().center().y()) <= 2
    )
    assert panel.simple_split_check.geometry().center().y() > panel.simple_uneven_check.geometry().center().y() + 10

    # Removed help texts are no longer present in the analysis panel.
    label_texts = [lbl.text() for lbl in panel.analysis_tab.findChildren(type(panel.preview_label))]
    assert not any("只需描述画面中的粒子特征" in text for text in label_texts)
    assert not any("漏检往右，噪点往左" in text for text in label_texts)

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
