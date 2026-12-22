"""Tests for resizable bottom results dock height."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from qtracker.core.config import AppSettings
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow


def _make_window(tmp_path, qtbot):
    ctrl = DocumentController(
        app_settings=AppSettings(auto_analyze_on_open=False, auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1100, 760)
    window.show()
    qtbot.waitExposed(window)
    return window, ctrl


def test_results_dock_height_can_be_resized_by_handle_and_api(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        dock = window.results_dock
        dock.show()
        qapp.processEvents()
        handle = dock.resize_handle
        assert handle.isVisible()
        assert handle.cursor().shape() == Qt.CursorShape.SizeVerCursor
        assert handle.toolTip()
        # Dock can shrink well below the old 240 px minimum.
        assert dock.minimumHeight() <= 120
        window.resizeDocks([dock], [110], Qt.Orientation.Vertical)
        qapp.processEvents()
        assert dock.height() == pytest.approx(110, abs=5)

        # Dragging the handle upward enlarges the dock.
        start_height = dock.height()
        handle.sig_drag_started.emit()
        handle.sig_drag_moved.emit(-80)
        qapp.processEvents()
        assert dock.height() > start_height

        # Dragging downward shrinks it, clamped at the minimum height.
        height_before = dock.height()
        handle.sig_drag_started.emit()
        handle.sig_drag_moved.emit(height_before)
        qapp.processEvents()
        assert dock.height() <= height_before
        assert dock.height() >= dock.minimumHeight()

        # Contracting beyond the limit never shrinks below minimumHeight.
        handle.sig_drag_started.emit()
        handle.sig_drag_moved.emit(5000)
        qapp.processEvents()
        assert dock.height() == dock.minimumHeight()
        handle.sig_drag_finished.emit()
    finally:
        ctrl.shutdown()
        window.close()
