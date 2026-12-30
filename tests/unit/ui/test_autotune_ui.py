"""Tests for v3.6 smart parameter UI, auto-tuning workflow, sample picking and diagnostics."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from qtracker.core.config import AppSettings
from qtracker.core.detection.autotune import (
    AutoTuneResult,
    DiagnosticHint,
    SampleBox,
    SemanticAnalysisConfig,
    compile_semantic_to_params,
)
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams
from qtracker.ui.canvas import CanvasTool, CanvasWidget
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from qtracker.ui.panels.parameter_panel import ParameterPanel
from tests.fixtures.video_factory import make_video


def _make_window(tmp_path, qtbot, **settings_kwargs):
    settings = AppSettings(**{"auto_analyze_on_open": False, "auto_preview": False, **settings_kwargs})
    ctrl = DocumentController(
        app_settings=settings,
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    window.resize(1000, 700)
    window.show()
    qtbot.waitExposed(window)
    return window, ctrl


def _open_video_ui(qtbot, window, ctrl, video):
    ready = []
    ctrl.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    assert window.open_path(video) is True
    qtbot.waitUntil(lambda: ctrl.meta_ready and 0 in ready, timeout=5000)
    qtbot.waitUntil(lambda: window.canvas.image() is not None, timeout=5000)


def test_parameter_panel_simple_mode_semantic_mapping_and_diagnostics(qapp, qtbot, tmp_path):
    bundled = tmp_path / "bundled"
    panel = ParameterPanel(presets_dir=tmp_path / "presets", bundled_presets_dir=bundled)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    assert panel.panel_mode() == "simple"
    assert panel.content_stack.currentIndex() == 0

    emitted = []
    panel.sig_params_changed.connect(emitted.append)
    # Adjust simple diameter range and sensitivity
    panel.simple_polarity_combo.setCurrentIndex(panel.simple_polarity_combo.findData("dark_on_bright"))
    panel.simple_diameter_min_spin.setValue(6.0)
    panel.simple_diameter_max_spin.setValue(20.0)
    panel.simple_sensitivity_slider.setValue(80)
    panel.simple_uneven_check.setChecked(True)
    panel.simple_split_check.setChecked(True)
    qapp.processEvents()
    assert emitted
    params = panel.params()
    assert params.detection.invert is True
    assert params.detection.background_correction is True
    assert params.detection.split_enabled is True
    assert params.detection.min_area < params.detection.max_area
    assert params.tracking.search_radius_px > 0

    # Switch to expert mode and customize a parameter not covered by simple controls
    panel.mode_expert_button.click()
    assert panel.panel_mode() == "expert"
    assert panel.content_stack.currentIndex() == 1
    panel.subpixel_check.setChecked(False)
    qapp.processEvents()
    assert panel.simple_custom_label.isVisible() or panel.params().detection.subpixel is False

    # Diagnostic hint action applies suggested parameters
    suggested = compile_semantic_to_params(SemanticAnalysisConfig(diameter_min_px=4, diameter_max_px=16))
    panel.set_diagnostic_hints(
        [
            DiagnosticHint(
                code="test_fix",
                severity="warning",
                message="测试诊断提示",
                action_label="一键修复",
                suggested_params=suggested,
            )
        ]
    )
    assert panel.diagnosis_container.isVisible()
    buttons = panel.diagnosis_container.findChildren(type(panel.autotune_button))
    fix_btn = next(b for b in buttons if b.text() == "一键修复")
    before_emit = len(emitted)
    fix_btn.click()
    qapp.processEvents()
    assert len(emitted) > before_emit
    assert panel.params().detection == suggested.detection
    assert not panel.diagnosis_container.isVisible()


def test_canvas_sample_pick_click_and_drag(qapp, qtbot):
    widget = CanvasWidget()
    qtbot.addWidget(widget)
    widget.resize(400, 300)
    widget.set_frame_size(200, 100)
    arr = np.full((100, 200, 3), 40, dtype=np.uint8)
    widget.set_image(arr, frame_index=0)
    widget.fit_to_window()
    widget.show()
    qtbot.waitExposed(widget)
    widget._scale = 1.0
    widget._offset = QPointF(0.0, 0.0)
    widget._fit_mode = False
    widget.update()
    widget.set_tool(CanvasTool.SAMPLE_PICK)
    assert widget.current_tool() == CanvasTool.SAMPLE_PICK
    picked = []
    cleared = []
    cancelled = []
    widget.sig_sample_picked.connect(lambda box, pos: picked.append((box, pos)))
    widget.sig_sample_boxes_cleared.connect(lambda: cleared.append(True))
    widget.sig_sample_pick_cancelled.connect(lambda: cancelled.append(True))

    # Single click picks a small box around the point
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(50, 40))
    assert len(picked) == 1
    box, is_pos = picked[-1]
    assert isinstance(box, SampleBox)
    assert is_pos is True
    assert box.w > 4 and box.h > 4
    assert abs((box.x + box.w / 2) - 50) <= 2
    assert abs((box.y + box.h / 2) - 40) <= 2

    # Drag draws a rectangular sample; Alt marks negative
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(80, 20))
    QTest.mouseMove(widget, QPoint(120, 70))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(120, 70))
    assert len(picked) == 2
    box2, pos2 = picked[-1]
    assert pos2 is True
    assert box2.x == pytest.approx(80, abs=2)
    assert box2.w == pytest.approx(40, abs=3)

    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, QPoint(30, 60))
    assert len(picked) == 3 and picked[-1][1] is False
    assert len(widget.sample_boxes()) == 3

    # Right-click context menu offers exiting sample picking mode
    widget.show_context_menu(QPointF(50, 50))
    menu = widget.context_menu()
    exit_action = next(a for a in menu.actions() if a.text() == "退出拾取调参")
    context_actions = []
    widget.sig_context_action.connect(lambda name, payload: context_actions.append((name, payload)))
    exit_action.trigger()
    assert context_actions and context_actions[-1][0] == "cancel_sample_pick"
    widget.show_context_menu(QPointF(50, 50))
    widget.context_menu().close()

    # Escape clears boxes and requests canceling picking mode
    widget.keyPressEvent(
        __import__("PySide6.QtGui", fromlist=["QKeyEvent"]).QKeyEvent(
            __import__("PySide6.QtCore", fromlist=["QEvent"]).QEvent.Type.KeyPress,
            Qt.Key.Key_Escape,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert widget.sample_boxes() == []
    assert cleared
    assert cancelled


def test_sample_pick_mode_can_be_cancelled(qapp, qtbot, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtCore import Qt as QtCore
    from PySide6.QtTest import QTest

    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        window.parameter_panel.sample_pick_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        assert window.tool_options_stack.currentIndex() == 4
        assert window.sample_exit_button.isVisible()

        # Clicking canvas creates a sample box while staying in picking mode
        QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, QtCore.KeyboardModifier.NoModifier, QPoint(80, 80))
        qapp.processEvents()
        assert len(window.canvas.sample_boxes()) == 1
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK

        # Escape exits picking mode, clears boxes and cancels pending tuning
        QTest.keyClick(window.canvas, QtCore.Key.Key_Escape)
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SELECT
        assert window.parameter_panel.sample_pick_button.isChecked() is False
        assert window.canvas.sample_boxes() == []
        qtbot.waitUntil(lambda: not ctrl.is_autotuning, timeout=5000)

        # Clicking the panel sample button again toggles the mode off
        window.parameter_panel.sample_pick_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        window.parameter_panel.sample_pick_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SELECT
        assert window.parameter_panel.sample_pick_button.isChecked() is False

        # The explicit tool-bar exit button also returns to the previous tool
        window.parameter_panel.sample_pick_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        window.sample_exit_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SELECT
        assert window.parameter_panel.sample_pick_button.isChecked() is False
        assert window.canvas.sample_boxes() == []

        # Entering via toolbar action or shortcut checks the panel button; leaving unchecks it.
        window.action_tool_sample.trigger()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        window._set_tool(CanvasTool.SELECT)
        qapp.processEvents()
        assert window.parameter_panel.sample_pick_button.isChecked() is False

        # Context-menu cancel action exits picking mode as well
        window.parameter_panel.sample_pick_button.click()
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SAMPLE_PICK
        assert window.parameter_panel.sample_pick_button.isChecked() is True
        window._on_context_action("cancel_sample_pick", {})
        qapp.processEvents()
        assert window.canvas.current_tool() == CanvasTool.SELECT
        assert window.parameter_panel.sample_pick_button.isChecked() is False
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_controller_and_window_autotune_workflow_and_undo(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=6, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        before_params = ctrl.document.data.params.model_copy(deep=True)
        assert window.parameter_panel.panel_mode() == "simple"
        finished = []
        ctrl.sig_autotune_finished.connect(finished.append)
        window.parameter_panel.autotune_button.click()
        qtbot.waitUntil(lambda: bool(finished), timeout=8000)
        qtbot.waitUntil(lambda: not ctrl.is_autotuning, timeout=5000)
        result = finished[-1]
        assert isinstance(result, AutoTuneResult)
        assert result.preview_count >= 1
        assert ctrl.document.data.params == ctrl.document.data.params.model_copy(deep=True)
        # autotune result params should be applied (or normalized equivalent)
        assert ctrl.document.data.params.detection == result.params.detection
        # Parameter panel no longer displays explanatory/status copy for autotune.
        assert not hasattr(window.parameter_panel, "autotune_status_label")
        assert ctrl.dirty is True
        assert ctrl.can_undo_autotune is True
        assert window.parameter_panel.undo_autotune_button.isEnabled()

        undone = []
        ctrl.sig_autotune_undone.connect(lambda: undone.append(True))
        window.parameter_panel.undo_autotune_button.click()
        qapp.processEvents()
        assert undone
        assert ctrl.document.data.params.detection == before_params.detection
        assert ctrl.document.data.params.tracking == before_params.tracking
        assert not ctrl.can_undo_autotune
        assert not window.parameter_panel.undo_autotune_button.isEnabled()
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_sample_driven_autotune_from_canvas_signal(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        window.parameter_panel.mode_simple_button.click()
        window.canvas.set_tool(CanvasTool.SAMPLE_PICK)
        finished = []
        ctrl.sig_autotune_finished.connect(finished.append)
        # Blob centers in pattern blobs: width/4=40, 80, 120; height/4=30, 60, 90; radius 4
        box = SampleBox(x=32, y=22, w=16, h=16, is_positive=True)
        window._on_canvas_sample_picked(box, True)
        qtbot.waitUntil(lambda: bool(finished), timeout=8000)
        qtbot.waitUntil(lambda: not ctrl.is_autotuning, timeout=5000)
        result = finished[-1]
        assert result.preview_count >= 1
        assert ctrl.document.data.params.detection.min_area < ctrl.document.data.params.detection.max_area
        assert ctrl.can_undo_autotune is True
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_preview_diagnostic_fix_applied_in_window(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=True)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        # Set parameters that detect candidates but reject all due to huge min_area
        AnalysisParams(
            detection=DetectionParams(
                mode=DetectionMode.OTSU,
                invert=False,
                min_area=5000.0,
                max_area=9000.0,
            )
        )
        window.parameter_panel.mode_expert_button.click()
        window.parameter_panel.min_area_spin.setValue(5000.0)
        window.parameter_panel.max_area_spin.setValue(9000.0)
        window.parameter_panel.mode_combo.setCurrentIndex(
            window.parameter_panel.mode_combo.findData(DetectionMode.OTSU.value)
        )
        qtbot.waitUntil(lambda: ctrl.document.data.params.detection.min_area == 5000.0, timeout=3000)
        qtbot.waitUntil(lambda: len(window.parameter_panel.diagnostic_hints()) > 0, timeout=6000)
        hints = window.parameter_panel.diagnostic_hints()
        assert any(h.code == "all_rejected_too_small" for h in hints)
        buttons = window.parameter_panel.diagnosis_container.findChildren(type(window.parameter_panel.autotune_button))
        fix_btn = next(b for b in buttons if "放宽最小面积" in b.text())
        fix_btn.click()
        qtbot.waitUntil(lambda: ctrl.document.data.params.detection.min_area < 5000.0, timeout=3000)
        assert ctrl.document.data.params.detection.min_area > 0
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_repeated_smart_recommend_refreshes_preview_even_when_params_unchanged(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot, auto_preview=True)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=6, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        preview_ready = []
        ctrl.sig_preview_ready.connect(preview_ready.append)
        qtbot.waitUntil(lambda: len(preview_ready) >= 1, timeout=6000)
        qtbot.waitUntil(lambda: window.canvas._preview_mask is not None, timeout=5000)

        finished = []
        ctrl.sig_autotune_finished.connect(finished.append)
        before_preview = len(preview_ready)
        window.parameter_panel.autotune_button.click()
        qtbot.waitUntil(lambda: len(finished) >= 1, timeout=8000)
        qtbot.waitUntil(lambda: not ctrl.is_autotuning, timeout=5000)
        first_params = ctrl.document.data.params.model_copy(deep=True)
        qtbot.waitUntil(lambda: len(preview_ready) > before_preview, timeout=6000)
        first_mask_size = window.canvas._preview_mask.size()
        assert not first_mask_size.isEmpty()

        # Second click on the same frames yields identical params; preview must still refresh
        # and show the mask again instead of being lost after the previous preview cancel.
        before_preview = len(preview_ready)
        window.parameter_panel.autotune_button.click()
        qtbot.waitUntil(lambda: len(finished) >= 2, timeout=8000)
        qtbot.waitUntil(lambda: not ctrl.is_autotuning, timeout=5000)
        assert ctrl.document.data.params == first_params
        qtbot.waitUntil(lambda: len(preview_ready) > before_preview, timeout=6000)
        qtbot.waitUntil(lambda: window.canvas._preview_mask is not None, timeout=5000)
        assert window.canvas._preview_mask.size() == first_mask_size
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_app_settings_new_fields_roundtrip_defaults(tmp_path):
    from qtracker.core.config import load_app_settings, save_app_settings

    settings = AppSettings(parameter_panel_mode="expert", auto_tune_on_open=True)
    path = tmp_path / "settings.json"
    save_app_settings(path, settings)
    loaded = load_app_settings(path)
    assert loaded.parameter_panel_mode == "expert"
    assert loaded.auto_tune_on_open is True
    assert AppSettings().parameter_panel_mode == "simple"
    assert AppSettings().auto_tune_on_open is False
