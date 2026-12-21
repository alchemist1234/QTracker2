"""Integration regressions for v3.0-v3.4 UI review fixes."""

from __future__ import annotations

import re
import threading
import time
from fractions import Fraction
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from qtracker.core.config import AppSettings, Preset
from qtracker.core.models import Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DetectionParams, DisplaySettings
from qtracker.core.project import ProjectData, load_project, save_project
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from qtracker.ui.panels.parameter_panel import ParameterPanel
from tests.fixtures.video_factory import make_video


def _make_window(tmp_path, qtbot, **settings_kwargs):
    settings = AppSettings(
        **{"auto_analyze_on_open": False, "auto_preview": False, **settings_kwargs}
    )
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


def test_save_keeps_canvas_frame_zoom_and_filter(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        window.canvas.zoom_by(1.5, window.canvas.rect().center())
        zoom_before = window.canvas.current_scale()
        image_before = window.canvas.image()
        assert image_before is not None
        window.particle_list.filter_edit.setText("1-3")
        qapp.processEvents()
        assert window.particle_list.filter_edit.text() == "1-3"
        project = tmp_path / "saved.qtrk"
        assert ctrl.save_as(project) is True
        assert window.canvas.image() is not None
        assert window.canvas.image().size() == image_before.size()
        assert window.canvas.current_scale() == pytest.approx(zoom_before)
        assert window.particle_list.filter_edit.text() == "1-3"
        assert ctrl.filter_ids == frozenset({1, 2, 3})
    finally:
        ctrl.shutdown()
        window.close()


def test_typing_filter_range_is_not_rewritten(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        edit = window.particle_list.filter_edit
        edit.setFocus()
        QTest.keyClicks(edit, "10-2")
        qapp.processEvents()
        assert edit.text() == "10-2"
        assert ctrl.filter_ids == frozenset(range(2, 11))
    finally:
        ctrl.shutdown()
        window.close()


def test_cancel_all_tasks_emits_analysis_state_false(qapp, qtbot, tmp_path, monkeypatch):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=64, height=48, frame_count=4, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        states = []
        ctrl.sig_analysis_state_changed.connect(states.append)
        started = threading.Event()

        def slow_analysis(ctx, *, source_path, params):
            started.set()
            while not ctx.cancelled:
                time.sleep(0.01)
            ctx.check_cancelled()

        monkeypatch.setattr(
            "qtracker.ui.controllers.document_controller.run_analysis", slow_analysis
        )
        assert ctrl.start_analysis() is True
        assert started.wait(2.0)
        window.parameter_panel.set_analysis_running(True)
        ctrl._cancel_all_tasks(wait_ms=1000)
        assert False in states
        assert window.parameter_panel.start_button.text() == "开始分析"
        assert window.parameter_panel.analysis_content.isEnabled()
        assert not ctrl.is_analyzing
    finally:
        ctrl.shutdown()
        window.close()


def test_readonly_save_as_preserves_manifest_source(qapp, qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    video = make_video(tmp_path / "clip.avi", width=64, height=48, frame_count=4, fps=10)
    meta = VideoMeta(width=64, height=48, fps=Fraction(10, 1), frame_count=4)
    data = ProjectData(
        source_meta=meta,
        source_path=video,
        frame_range=FrameRange(0, 4),
        params=AnalysisParams(frame_range=FrameRange(0, 4)),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=TrackSet.from_tracks([Track(1, [0, 1], [5.0, 6.0], [5.0, 6.0])], next_id=2),
    )
    project = tmp_path / "ro.qtrk"
    save_project(project, data, app_version="3.5.0")
    original_source = load_project(project).manifest.source
    video.unlink()
    ctrl = DocumentController(
        app_settings=AppSettings(auto_preview=False),
        app_settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "autosave",
        presets_dir=tmp_path / "presets",
    )
    window = MainWindow(ctrl)
    qtbot.addWidget(window)
    try:
        ctrl.source_locate_handler = lambda loaded: ("readonly", None)
        assert ctrl.open_project(project) is True
        assert ctrl.is_read_only
        copy_path = tmp_path / "copy.qtrk"
        assert ctrl.save_as(copy_path) is True
        copied = load_project(copy_path, locate_source=False).manifest.source
        assert copied.filename == original_source.filename
        assert copied.fingerprint == original_source.fingerprint
        assert copied.size_bytes == original_source.size_bytes
    finally:
        ctrl.shutdown()
        window.close()


def test_parameter_panel_ascii_slug_and_import_applies_preset(qapp, qtbot, tmp_path):
    presets_dir = tmp_path / "presets"
    bundled = Path(__file__).resolve().parents[2] / "qtracker" / "resources" / "presets"
    panel = ParameterPanel(presets_dir=presets_dir, bundled_presets_dir=bundled)
    qtbot.addWidget(panel)
    assert panel.save_preset_as("默认参数", "说明") is True
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", panel.current_preset_slug())
    assert (presets_dir / (panel.current_preset_slug() + ".qpreset")).is_file()
    # Builtin slug collisions must be avoided.
    slug = panel._slug_for_name("default")
    assert slug not in {info.slug for info in panel.preset_infos()}
    # Importing applies the imported preset parameters to the panel.
    external = tmp_path / "external.qpreset"
    preset = Preset(
        name="外部参数",
        analysis=AnalysisParams(detection=DetectionParams(threshold=177)),
        display=DisplaySettings(show_particles=False),
    )
    external.write_text(preset.model_dump_json(), encoding="utf-8")
    assert panel.import_preset(external) is True
    assert panel.params().detection.threshold == 177
    assert panel.current_preset_slug() == "外部参数" or panel.current_preset_slug().isascii()
