"""Tests for preset save/delete dialogs, validation and selection state."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog

from qtracker.core.config import AppSettings, load_preset
from qtracker.ui.controllers import DocumentController
from qtracker.ui.dialogs import SavePresetDialog
from qtracker.ui.main_window import MainWindow
from qtracker.ui.panels.parameter_panel import ParameterPanel

BUNDLED_PRESETS = Path(__file__).resolve().parents[3] / "qtracker" / "resources" / "presets"


def _panel(tmp_path, qtbot, *, bundled=BUNDLED_PRESETS):
    panel = ParameterPanel(
        presets_dir=tmp_path / "presets",
        bundled_presets_dir=bundled,
    )
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    return panel


def test_save_preset_dialog_disables_confirm_until_name_entered(qapp, qtbot):
    dialog = SavePresetDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    qapp.processEvents()
    assert dialog.windowTitle() == "保存预设"
    assert dialog.ok_button is not None
    assert dialog.ok_button.isEnabled() is False

    dialog.name_edit.setText("   ")
    qapp.processEvents()
    assert dialog.ok_button.isEnabled() is False
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Rejected

    dialog.name_edit.setText("我的预设")
    qapp.processEvents()
    assert dialog.ok_button.isEnabled() is True
    dialog.name_edit.clear()
    qapp.processEvents()
    assert dialog.ok_button.isEnabled() is False


def test_overwrite_existing_preset_prompts_and_can_cancel(qapp, qtbot, tmp_path):
    panel = _panel(tmp_path, qtbot)
    panel.mode_expert_button.click()
    qapp.processEvents()
    panel.threshold_spin.setValue(111)
    assert panel.save_preset_as("同名预设", "第一版") is True
    slug = panel.current_preset_slug()
    assert slug is not None
    preset_path = next(info.path for info in panel.preset_infos() if info.slug == slug)
    assert load_preset(preset_path).analysis.detection.threshold == 111

    panel.threshold_spin.setValue(144)
    prompts = []

    def decline(name: str) -> bool:
        prompts.append(name)
        return False

    panel.confirm_overwrite_preset = decline
    changed = []
    panel.sig_preset_changed.connect(changed.append)
    assert panel.save_preset_as("同名预设", "取消覆盖") is False
    assert prompts == ["同名预设"]
    assert not changed
    assert load_preset(preset_path).analysis.detection.threshold == 111

    panel.confirm_overwrite_preset = lambda name: True
    assert panel.save_preset_as("同名预设", "第二版") is True
    updated = load_preset(preset_path)
    assert updated.description == "第二版"
    assert updated.analysis.detection.threshold == 144


def test_delete_preset_confirmation_and_builtin_warning(qapp, qtbot, tmp_path):
    panel = _panel(tmp_path, qtbot)
    assert panel.select_preset("default") is True
    assert panel.current_preset_slug() == "default"

    toasts = []
    panel.sig_toast.connect(lambda level, message: toasts.append((level, message)))
    assert panel.delete_current_preset() is False
    assert toasts == [("warning", "内置预设不可删除")]
    assert "内置预设不可删除" not in panel.error_label.text()
    assert panel.select_preset("default") is True

    assert panel.save_preset_as("可删除预设", "说明") is True
    slug = panel.current_preset_slug()
    assert slug is not None
    asks = []
    panel.confirm_delete_preset = lambda name: asks.append(name) or False
    assert panel.delete_current_preset() is False
    assert asks == ["可删除预设"]
    assert any(info.slug == slug for info in panel.preset_infos())
    assert panel.current_preset_slug() == slug

    panel.confirm_delete_preset = lambda name: True
    assert panel.delete_current_preset() is True
    assert all(info.slug != slug for info in panel.preset_infos())
    assert panel.current_preset_slug() is None
    assert panel.preset_combo.currentIndex() == -1


def test_builtin_delete_warning_uses_window_toast(qapp, qtbot, tmp_path):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 720)
    window.show()
    qtbot.waitExposed(window)
    try:
        panel = window.parameter_panel
        assert panel.select_preset("default") is True
        panel.error_label.setText("")
        assert panel.delete_current_preset() is False
        qapp.processEvents()
        assert any("内置预设不可删除" in msg for msg in window.toast_widget.active_messages())
        assert panel.error_label.text() == ""
    finally:
        ctrl.shutdown()
        window.close()


def test_preset_selection_clears_after_parameter_edit_or_smart_recommend(qapp, qtbot, tmp_path):
    panel = _panel(tmp_path, qtbot)
    assert panel.select_preset("default") is True
    assert panel.preset_combo.currentData() == "default"
    assert panel.preset_combo.currentIndex() >= 0

    # Expert parameter edit switches the combo to the unselected custom state.
    panel.mode_expert_button.click()
    qapp.processEvents()
    panel.threshold_spin.setValue(140)
    assert panel.current_preset_slug() is None
    assert panel.preset_combo.currentIndex() == -1
    assert panel.preset_combo.currentData() is None
    assert panel.preset_combo.placeholderText() == "自定义参数"

    # Simple parameter edit also clears the selection.
    assert panel.select_preset("default") is True
    panel.mode_simple_button.click()
    qapp.processEvents()
    panel.simple_sensitivity_slider.setValue(64)
    assert panel.current_preset_slug() is None
    assert panel.preset_combo.currentIndex() == -1

    # Clicking smart recommendation unselects the preset immediately.
    assert panel.select_preset("default") is True
    requested = []
    panel.sig_autotune_requested.connect(lambda: requested.append(True))
    panel.autotune_button.click()
    qapp.processEvents()
    assert requested
    assert panel.current_preset_slug() is None
    assert panel.preset_combo.currentIndex() == -1
