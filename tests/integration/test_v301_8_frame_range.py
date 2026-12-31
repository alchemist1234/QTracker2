"""Integration tests for v3.0.1-8 analysis/export frame range workflow."""

from __future__ import annotations

import json
from fractions import Fraction

from qtracker.cli import build_parser, cmd_export_data
from qtracker.core.config import AppSettings
from qtracker.core.io import DataExportOptions, export_metrics_data
from qtracker.core.models import Calibration, FrameRange, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DisplaySettings
from qtracker.core.project import ProjectData, save_project
from qtracker.ui.controllers import DocumentController
from qtracker.ui.main_window import MainWindow
from qtracker.ui.playback import LoopMode
from tests.fixtures.video_factory import make_video


class FakeTask:
    def check_cancelled(self):
        pass

    def report(self, *_args):
        pass


def _make_window(tmp_path, qtbot):
    settings = AppSettings(auto_analyze_on_open=False, auto_preview=False)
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


def test_main_window_range_controls_stale_hint_and_selected_loop_fallback(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=5, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        panel = window.parameter_panel
        assert not hasattr(panel, "start_frame_spin")
        assert not hasattr(panel, "end_frame_spin")
        assert not hasattr(panel, "sig_frame_range_changed")
        assert hasattr(panel, "roi_button")
        # Existing tracks are not clipped or deleted when the analysis range changes.
        ctrl.document.data.tracks = TrackSet.from_tracks(
            [Track(1, [0, 1, 2, 3, 4], [1.0, 2.0, 3.0, 4.0, 5.0], [1.0] * 5)], next_id=2
        )
        ctrl.set_frame_range(FrameRange(1, 4))
        qapp.processEvents()
        assert "建议重新分析" in window.status_message_label.text()
        assert ctrl.document.data.tracks.get(1).frames.tolist() == [0, 1, 2, 3, 4]
        # Start/end buttons operate relative to the effective full-video range.
        ctrl.set_frame_range(None)
        ctrl.set_frame(2)
        window.timeline.set_start_button.click()
        assert ctrl.document.data.frame_range == FrameRange(2, 5)
        ctrl.set_frame(0)
        window.timeline.set_end_button.click()
        assert ctrl.document.data.frame_range == FrameRange(0, 1)
        ctrl.set_frame_range(None)
        ctrl.set_frame(2)
        window.timeline.set_start_button.click()
        assert ctrl.document.data.frame_range == FrameRange(2, 5)
        # Selected loop uses the analysis range and falls back with notice when cleared.
        window.timeline.loop_actions[LoopMode.SELECTED].trigger()
        assert window.timeline.loop_mode == LoopMode.SELECTED
        assert window.playback.loop_mode == LoopMode.SELECTED
        ctrl.set_frame_range(None)
        qapp.processEvents()
        assert window.timeline.loop_mode == LoopMode.OFF
        assert window.playback.loop_mode == LoopMode.OFF
        assert "循环已关闭" in window.status_message_label.text()
        # Full-video browsing is never locked by a narrowed range.
        ctrl.set_frame_range(FrameRange(2, 4))
        ctrl.set_frame(0)
        assert ctrl.current_frame == 0
        window.playback.seek(4)
        assert window.playback.current_frame == 4
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_playback_selected_loop_range_edit_while_playing(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=20, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        ctrl.set_frame_range(FrameRange(2, 10))
        window.timeline.loop_actions[LoopMode.SELECTED].trigger()
        clock = {"now": 0.0}
        window.playback._clock = lambda: clock["now"]
        ctrl.set_frame(5)
        window.playback.seek(5)
        window.playback.play()
        window.playback._timer.stop()
        clock["now"] += 0.2
        window.playback.on_tick()
        assert window.playback.current_frame == 7
        # Changing range but keeping current frame inside: no jump, playback continues.
        ctrl.set_frame_range(FrameRange(3, 12))
        assert window.playback.current_frame == 7
        clock["now"] += 0.1
        window.playback.on_tick()
        assert window.playback.current_frame == 8
        assert window.playback.playing is True
        # New range excludes current frame: restart from new range start.
        ctrl.set_frame_range(FrameRange(1, 7))
        assert window.playback.current_frame == 1
        assert window.playback.playing is True
        clock["now"] += 0.1
        window.playback.on_tick()
        assert window.playback.current_frame == 2
        window.playback.pause()
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def test_reanalysis_narrowed_range_replaces_old_tracks_and_full_export(qapp, qtbot, tmp_path):
    window, ctrl = _make_window(tmp_path, qtbot)
    try:
        video = make_video(tmp_path / "v.avi", width=160, height=120, frame_count=8, fps=10, pattern="blobs")
        _open_video_ui(qtbot, window, ctrl, video)
        finished = []
        ctrl.sig_analysis_finished.connect(lambda ok, _msg: finished.append(ok))
        assert ctrl.start_analysis() is True
        qtbot.waitUntil(lambda: not ctrl.is_analyzing and finished == [True], timeout=10000)
        old_tracks = ctrl.document.data.tracks
        assert old_tracks.all_observation_count() > 0
        assert max(int(f) for t in old_tracks for f in t.frames) == 7
        ctrl.confirm_reanalysis = lambda: True
        ctrl.set_frame_range(FrameRange(0, 4))
        finished.clear()
        assert ctrl.start_analysis() is True
        qtbot.waitUntil(lambda: not ctrl.is_analyzing and finished == [True], timeout=10000)
        new_tracks = ctrl.document.data.tracks
        assert new_tracks.all_observation_count() > 0
        frames = [int(f) for t in new_tracks for f in t.frames]
        assert frames and max(frames) <= 3
        # Full-video data export contains no observations from old frames 5-8.
        out = tmp_path / "full.json"
        export_metrics_data(
            FakeTask(),
            track_set=new_tracks,
            timebase=ctrl.timebase,
            calibration=ctrl.document.data.calibration,
            options=DataExportOptions(output_path=out, fmt="json", frame_range=None),
        )
        payload = json.loads(out.read_text(encoding="utf-8"))
        exported_frames = [obs["frame"] for t in payload["tracks"] for obs in t["observations"]]
        assert exported_frames and max(exported_frames) <= 4
        # Reanalysis replaces the whole TrackSet; undo restores the old full result.
        ctrl.undo()
        assert max(int(f) for t in ctrl.document.data.tracks for f in t.frames) == 7
        ctrl.redo()
        assert max(int(f) for t in ctrl.document.data.tracks for f in t.frames) <= 3
    finally:
        ctrl._ask_save_changes = lambda: "discard"
        ctrl.shutdown()
        window.close()


def _save_project_with_tracks(path, frame_range):
    meta = VideoMeta(width=64, height=48, fps=Fraction(10, 1), frame_count=10)
    data = ProjectData(
        source_meta=meta,
        source_path=None,
        frame_range=frame_range,
        params=AnalysisParams(),
        calibration=Calibration(),
        display=DisplaySettings(),
        tracks=TrackSet.from_tracks([Track(1, list(range(10)), [float(i) for i in range(10)], [0.0] * 10)], next_id=2),
    )
    save_project(path, data, app_version="3.0.1")


def _cli_export(project, out, *extra):
    args = build_parser().parse_args(
        ["export-data", str(project), "--format", "json", "--out", str(out), *extra, "--quiet"]
    )
    assert cmd_export_data(args) == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    return sorted(obs["frame"] for t in payload["tracks"] for obs in t["observations"])


def test_cli_export_data_frames_all_frames_and_project_default(tmp_path):
    project = tmp_path / "range.qtrk"
    _save_project_with_tracks(project, FrameRange(2, 5))  # 1-based 3-5
    assert _cli_export(project, tmp_path / "default.json") == [3, 4, 5]
    assert _cli_export(project, tmp_path / "all.json", "--all-frames") == list(range(1, 11))
    assert _cli_export(project, tmp_path / "custom.json", "--frames", "4-7") == [4, 5, 6, 7]
    # Old project without a saved frame_range defaults to all frames.
    legacy = tmp_path / "legacy.qtrk"
    _save_project_with_tracks(legacy, None)
    assert _cli_export(legacy, tmp_path / "legacy.json") == list(range(1, 11))
