"""Preset import/export UI buttons are removed while file-based preset APIs remain."""

from __future__ import annotations

from qtracker.core.config import load_preset
from qtracker.ui.panels.parameter_panel import ParameterPanel


def test_preset_ui_buttons_removed_but_programmatic_import_export_kept(qapp, qtbot, tmp_path):
    presets_dir = tmp_path / "presets"
    bundled = tmp_path / "bundled"
    panel = ParameterPanel(presets_dir=presets_dir, bundled_presets_dir=bundled)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    qapp.processEvents()

    assert not hasattr(panel, "import_preset_button")
    assert not hasattr(panel, "export_preset_button")
    assert not hasattr(panel, "_import_preset_dialog")
    assert not hasattr(panel, "_export_preset_dialog")

    assert panel.save_preset_as("便携预设", "导出导入能力保留") is True
    slug = panel.current_preset_slug()
    assert slug
    exported = tmp_path / "portable.qpreset"
    assert panel.export_preset(slug, exported) is True
    loaded = load_preset(exported)
    assert loaded.name == "便携预设"
    assert loaded.description == "导出导入能力保留"

    other = ParameterPanel(presets_dir=tmp_path / "other_presets", bundled_presets_dir=bundled)
    qtbot.addWidget(other)
    assert other.import_preset(exported) is True
    assert any(info.name == "便携预设" for info in other.preset_infos())
