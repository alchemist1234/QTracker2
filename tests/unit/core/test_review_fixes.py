"""Regression tests for v3.0-v3.4 review fixes (core/engine)."""

from __future__ import annotations

import csv
import json
import threading
import time
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from qtracker.core.detection.blobs import segment
from qtracker.core.errors import CoreValidationError, ExportError, ProjectCorruptError
from qtracker.core.io import DataExportFormat, DataExportOptions, export_metrics_data
from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams, DisplaySettings, TrackingParams
from qtracker.core.project import ProjectData, SourceStatus, load_project, save_project
from qtracker.core.timebase import TimeBase
from qtracker.core.tracking.edits import interpolate_gap, relabel_track, split_track
from qtracker.core.tracking.tracker import Tracker
from qtracker.core.detection.result import DetectionFrame
from qtracker.core.video.writer import VideoExportOptions, compute_output_size
from qtracker.engine.export_runner import export_video
from qtracker.ui.playback import PlaybackController
from tests.fixtures.video_factory import make_av_video, make_video


def _basic_data(tmp_path, *, width=64, height=48, frames=6):
    video = make_video(tmp_path / "clip.avi", width=width, height=height, frame_count=frames, fps=10)
    meta = VideoMeta(width=width, height=height, fps=Fraction(10, 1), frame_count=frames)
    return ProjectData(
        source_meta=meta,
        source_path=video,
        frame_range=FrameRange(0, frames),
        params=AnalysisParams(frame_range=FrameRange(0, frames)),
        calibration=Calibration(px_per_um=2.0),
        display=DisplaySettings(),
        tracks=TrackSet.from_tracks([Track(1, [0, 1], [10.0, 12.0], [20.0, 22.0])], next_id=2),
    )


def test_readonly_project_preserves_source_metadata_on_save_and_save_as(tmp_path):
    data = _basic_data(tmp_path)
    project = tmp_path / "original.qtrk"
    save_project(project, data, app_version="3.5.0")
    original_source = load_project(project).manifest.source
    data.source_path.unlink()
    loaded = load_project(project)
    assert loaded.source_status == SourceStatus.MISSING
    assert loaded.data.source_path is None
    # Same target save and save-as both preserve original source locator/fingerprint.
    save_project(project, loaded.data, app_version="3.5.0")
    copy_path = tmp_path / "copy.qtrk"
    save_project(copy_path, loaded.data, app_version="3.5.0")
    for target in (project, copy_path):
        manifest = load_project(target, locate_source=False).manifest
        assert manifest.source.filename == original_source.filename
        assert manifest.source.size_bytes == original_source.size_bytes
        assert manifest.source.fingerprint == original_source.fingerprint
        assert manifest.source.absolute_path == original_source.absolute_path


def test_project_export_roi_out_of_bounds_rejected(tmp_path):
    data = _basic_data(tmp_path)
    project = tmp_path / "roi.qtrk"
    save_project(project, data, app_version="3.5.0")
    tampered = tmp_path / "bad_roi.qtrk"
    with zipfile.ZipFile(project) as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            payload = zin.read(info.filename)
            if info.filename == "project.json":
                raw = json.loads(payload)
                raw["export_roi"] = [60, 0, 20, 10]  # width=64 -> x1=80 out of bounds
                payload = json.dumps(raw).encode("utf-8")
            zout.writestr(info, payload)
    with pytest.raises(ProjectCorruptError):
        load_project(tampered)


def test_uncalibrated_csv_and_xlsx_headers_have_no_duplicates(tmp_path):
    meta = VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=5)
    ts = TrackSet.from_tracks(
        [Track(1, [0, 1], [10.0, 12.0], [20.0, 22.0])], next_id=2
    )
    out = tmp_path / "uncal.csv"
    export_metrics_data(
        None,
        track_set=ts,
        timebase=TimeBase(meta),
        calibration=Calibration(),
        options=DataExportOptions(output_path=out, fmt=DataExportFormat.CSV),
    )
    rows = list(csv.reader(out.read_text(encoding="utf-8-sig").splitlines()))
    header = rows[0]
    assert len(header) == len(set(header))
    assert header[:7] == ["track_id", "frame", "time_s", "x_px", "y_px", "x", "y"]
    assert "speed_px_s" in header and "distance_px" in header


def test_pyav_bit_depth_and_frames_index_consistency(tmp_path):
    from qtracker.core.video.pyav_source import _bit_depth_from_pix_fmt, detect_rotation

    assert _bit_depth_from_pix_fmt("nv12") == 8
    assert _bit_depth_from_pix_fmt("nv16") == 8
    assert _bit_depth_from_pix_fmt("yuv410p") == 8
    assert _bit_depth_from_pix_fmt("yuv420p10le") == 10
    assert detect_rotation({"rotate": b"90"}) == 90
    assert detect_rotation({"rotate": "not-a-number"}) == 0
    video = make_av_video(tmp_path / "c.mp4", width=64, height=48, frames=4, pattern="index")
    from qtracker.core.video.source import create_source

    with create_source(video) as source:
        source.read_frame(0)
        assert source.meta.bit_depth == 8


def test_legacy_config_rejects_non_finite_numbers(tmp_path):
    from qtracker.compat.legacy_config import _to_float, _to_int

    assert _to_float("nan", 1.5) == 1.5
    assert _to_float("inf", 1.5) == 1.5
    assert _to_float("1e400", 1.5) == 1.5
    assert _to_int("1e400", 7) == 7
    assert _to_int("inf", 7) == 7
    assert _to_float("2.5", 1.0) == 2.5
    assert _to_int(3.9, 0) == 3


def test_models_validation_and_timebase_rounding():
    with pytest.raises(CoreValidationError):
        Track(1, [0.9, 2.1], [0.0, 0.0], [0.0, 0.0])
    with pytest.raises(CoreValidationError):
        Track(1, [0], [0.0], [0.0], sources=[1.2])
    with pytest.raises(CoreValidationError):
        TrackSet().from_csr(
            {
                "offsets": np.array([0], dtype=np.int64),
                "track_ids": np.array([], dtype=np.int32),
                "frames": np.array([], dtype=np.int32),
                "xs": np.array([], dtype=np.float32),
                "ys": np.array([], dtype=np.float32),
                "sources": np.array([], dtype=np.uint8),
                "next_id": 1,
            }
        )
    assert TimeBase.seconds_to_frames(0.29, Fraction(100, 1)) == 29
    assert TimeBase.seconds_to_frames(0.291, Fraction(100, 1)) == 29
    with pytest.raises(CoreValidationError):
        VideoMeta(width=10, height=10, fps="1/0", frame_count=1)


def test_gradient_invert_does_not_flood_background():
    gray = np.zeros((80, 80), dtype=np.uint8)
    gray[30:42, 30:42] = 200
    params_on = DetectionParams(mode=DetectionMode.GRADIENT, invert=True, sobel_threshold=50)
    params_off = DetectionParams(mode=DetectionMode.GRADIENT, invert=False, sobel_threshold=50)
    binary_on, _ = segment(gray, params_on)
    binary_off, _ = segment(gray, params_off)
    assert np.array_equal(binary_on, binary_off)
    assert binary_on.mean() < 255 / 4


def test_tracker_resets_tentative_hits_on_missed_frames():
    params = TrackingParams(search_radius_px=10, max_missing_frames=5, min_confirm_frames=3, prediction="none")
    frames = [
        DetectionFrame(frame=f, xs=[10.0], ys=[10.0], areas=[10.0], intensities=[100.0])
        for f in (0, 2, 4)
    ]
    result = Tracker(params).run(frames)
    assert result.ids() == []
    contiguous = [
        DetectionFrame(frame=f, xs=[10.0], ys=[10.0], areas=[10.0], intensities=[100.0])
        for f in (0, 1, 2)
    ]
    result2 = Tracker(params).run(contiguous)
    assert result2.ids() == [1]
    # Same tracker instance reused should not accumulate old stats.
    other = Tracker(params)
    other.run(frames)
    assert other.stats.deleted_tentative == 1 and other.stats.confirmed == 0
    other.run(contiguous)
    assert other.stats.confirmed == 1 and other.stats.deleted_tentative == 0


def test_edits_validation_fixes():
    ts = TrackSet.from_tracks([Track(1, [0, 2], [1.0, 3.0], [0.0, 0.0])], next_id=2)
    with pytest.raises(CoreValidationError):
        split_track(ts, 1, True)
    with pytest.raises(CoreValidationError):
        relabel_track(ts, 404, 404)
    with pytest.raises(CoreValidationError):
        interpolate_gap(ts, 1, True, 2)
    with pytest.raises(CoreValidationError):
        interpolate_gap(ts, 1, "0", 2)
    assert interpolate_gap(ts, 1, 0, 2) == 1


def test_export_runner_rejects_output_equal_to_source(tmp_path):
    video = make_video(tmp_path / "source.avi", width=64, height=48, frame_count=4, fps=10)
    options = VideoExportOptions(
        source_path=video,
        output_path=video,
        frame_range=FrameRange(0, 4),
        fps=Fraction(10, 1),
        render_overlay=False,
    )
    with pytest.raises(ExportError, match="不能与源视频相同"):
        export_video(None, options)
    assert list(tmp_path.glob(".part-*")) == []


def test_writer_even_dimensions_for_yuv422():
    assert compute_output_size(101, 63, None, 1.0, "yuv420p") == (100, 62)
    assert compute_output_size(101, 63, None, 1.0, "yuv422p10le") == (100, 63)
    assert compute_output_size(64, 48, ROI(1, 1, 21, 13), 1.0, "yuv422p10le") == (20, 13)


def test_playback_vfr_loop_wraps_and_loop_intersects_base(qapp):
    from qtracker.core.video.source import VideoIndex

    class Provider:
        def __init__(self):
            self.meta = VideoMeta(width=10, height=10, fps=Fraction(10, 1), frame_count=5)
            self.requests = []

        def request_frame(self, index, urgent=True):
            self.requests.append(index)

        def prefetch(self, indices):
            pass

        def clear_prefetch(self):
            pass

    times = np.array([0.0, 0.1, 0.3, 0.4, 0.6], dtype=np.float64)
    index = VideoIndex(
        frame_count=5,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=times,
        time_base=Fraction(1, 10),
        is_vfr=True,
    )
    meta = VideoMeta(width=10, height=10, fps=Fraction(10, 1), frame_count=5, is_vfr=True)
    tb = TimeBase(meta, index=index)
    clock = [0.0]
    provider = Provider()
    controller = PlaybackController(
        provider,
        lambda: tb,
        lambda: FrameRange(0, 5),
        clock=lambda: clock[0],
    )
    controller.set_loop(True, FrameRange(0, 5))
    controller.seek(0)
    controller.play()
    clock[0] = 0.66  # 0.66 % 0.6 = 0.06 -> frame 0 (old code stuck on frame 4)
    controller.on_tick()
    assert controller.playing is True
    assert controller.current_frame == 0
    controller.pause()
    controller.set_loop(True, FrameRange(3, 20))
    assert controller._active_range() == FrameRange(3, 5)
    with pytest.raises(ValueError):
        controller.set_loop(True, FrameRange(7, 20))


def test_task_manager_replace_existing_and_shutdown(qapp, qtbot):
    from qtracker.engine.tasks import TaskManager, TaskState, TaskConflictError

    manager = TaskManager(max_workers=2)
    gate = threading.Event()
    started = threading.Event()

    def first(ctx):
        started.set()
        gate.wait(2.0)
        return "first"

    try:
        first_id = manager.submit("work", "一", first, exclusive_key="k")
        assert started.wait(2.0)
        second_id = manager.submit("work", "二", lambda ctx: "second", exclusive_key="k", replace_existing=True)
        gate.set()
        qtbot.waitUntil(lambda: manager.get(second_id).state == TaskState.SUCCEEDED, timeout=4000)
        qtbot.waitUntil(lambda: manager.get(first_id).state == TaskState.CANCELLED, timeout=4000)
        assert manager.get(second_id).message == "完成"
    finally:
        gate.set()
        manager.shutdown()
    with pytest.raises(RuntimeError):
        manager.submit("work", "after", lambda ctx: 1)
