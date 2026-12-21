import threading
import time
from fractions import Fraction
from pathlib import Path

import av
import numpy as np
import pytest

from qtracker.core.errors import ExportError, OperationCancelled
from qtracker.core.models import Calibration, FrameRange, ROI, Track, TrackSet, VideoMeta
from qtracker.core.params import DisplaySettings
from qtracker.core.timebase import TimeBase
from qtracker.core.video.writer import VideoExportOptions, resolve_video_codec
from qtracker.engine.export_runner import export_video
from tests.fixtures.video_factory import make_video


class FakeTask:
    def __init__(self, cancel_event=None):
        self.cancel_event = cancel_event or threading.Event()
        self.progress = []
        self.messages = []

    def check_cancelled(self):
        if self.cancel_event.is_set():
            raise OperationCancelled("已取消")

    def report(self, progress, message=""):
        self.progress.append(progress)
        self.messages.append(message)


def _make_source(path, frames=5, width=120, height=90, fps=10) -> Path:
    make_video(path, width=width, height=height, frame_count=frames, fps=fps, pattern="blobs", fourcc="MJPG")
    return Path(path)


def _open_info(path: Path):
    container = av.open(str(path))
    try:
        stream = container.streams.video[0]
        frames = []
        for frame in container.decode(stream):
            frames.append(frame.to_ndarray(format="rgb24"))
        return stream, frames
    finally:
        container.close()


def test_export_clean_crop_scale_and_atomic_result(tmp_path, qapp):
    source = _make_source(tmp_path / "src.avi", frames=5, fps=10)
    out = tmp_path / "out.mp4"
    opts = VideoExportOptions(
        source_path=source,
        output_path=out,
        frame_range=FrameRange(1, 5),
        fps=Fraction(10, 1),
        crop=ROI(10, 10, 40, 30),
        scale=0.5,
        render_overlay=False,
        video_codec="libx264",
        quality="medium",
    )
    task = FakeTask()
    result = export_video(task, opts)
    assert result.output_path == out and out.exists()
    assert result.frames_written == 4
    assert result.file_size_bytes == out.stat().st_size > 0
    assert result.elapsed_s >= 0
    assert not (tmp_path / ".part-out.mp4").exists()
    assert task.progress and task.progress[-1] == 1.0
    assert task.messages[-1] == "导出完成"

    stream, frames = _open_info(out)
    assert len(frames) == 4
    assert (stream.width, stream.height) == (20, 14)
    assert float(stream.average_rate) == pytest.approx(10.0)
    assert frames[0].shape == (14, 20, 3)


def test_export_overlay_renders_primitives(tmp_path, qapp):
    source = _make_source(tmp_path / "src.avi", frames=4, fps=10)
    tracks = TrackSet.from_tracks(
        [Track(1, [0, 1, 2, 3], [20.0, 30.0, 40.0, 50.0], [30.0, 30.0, 30.0, 30.0])], next_id=2
    )
    timebase = TimeBase(VideoMeta(width=120, height=90, fps=Fraction(10, 1), frame_count=4))
    display = DisplaySettings(
        show_particles=True,
        show_marks=True,
        show_trajectories=True,
        show_frame_label=True,
        show_scale_bar=True,
        trail_mode="all",
        speed_units="px",
    )
    overlay_out = tmp_path / "overlay.mp4"
    opts = VideoExportOptions(
        source_path=source,
        output_path=overlay_out,
        frame_range=FrameRange(0, 4),
        fps=Fraction(10, 1),
        scale=0.5,
        render_overlay=True,
        display=display,
        tracks=tracks,
        calibration=Calibration(),
        timebase=timebase,
        video_codec="libx264",
        quality="high",
    )
    task = FakeTask()
    result = export_video(task, opts)
    assert result.frames_written == 4 and overlay_out.exists()
    stream, frames = _open_info(overlay_out)
    assert (stream.width, stream.height) == (60, 44)
    assert len(frames) == 4
    assert frames[0].mean() > 0  # has image content

    clean_out = tmp_path / "clean.mp4"
    clean = VideoExportOptions(
        source_path=source,
        output_path=clean_out,
        frame_range=FrameRange(0, 4),
        fps=Fraction(10, 1),
        scale=0.5,
        render_overlay=False,
        video_codec="libx264",
        quality="high",
    )
    export_video(FakeTask(), clean)
    _, clean_frames = _open_info(clean_out)
    diff = np.abs(frames[0].astype(np.int16) - clean_frames[0].astype(np.int16)).mean()
    assert diff > 0.5

    # render_overlay=True without overlay data falls back to clean export
    fallback_out = tmp_path / "fallback.mp4"
    fallback = VideoExportOptions(
        source_path=source,
        output_path=fallback_out,
        frame_range=FrameRange(0, 2),
        fps=Fraction(10, 1),
        render_overlay=True,
        video_codec="libx264",
    )
    assert export_video(FakeTask(), fallback).frames_written == 2


def test_export_cancel_pre_and_mid(tmp_path, qapp):
    source = _make_source(tmp_path / "src.avi", frames=10, fps=10)
    out = tmp_path / "cancelled.mp4"
    event = threading.Event()
    event.set()
    opts = VideoExportOptions(
        source_path=source,
        output_path=out,
        frame_range=FrameRange(0, 10),
        fps=Fraction(10, 1),
        render_overlay=False,
        video_codec="libx264",
    )
    with pytest.raises(OperationCancelled):
        export_video(FakeTask(event), opts)
    assert not out.exists() and not (tmp_path / ".part-cancelled.mp4").exists()
    assert not list(tmp_path.glob("*.mp4"))

    event2 = threading.Event()

    class CancelAfterTask(FakeTask):
        def report(self, progress, message=""):
            super().report(progress, message)
            if progress is not None and progress >= 0.2:
                event2.set()

    with pytest.raises(OperationCancelled):
        export_video(CancelAfterTask(event2), opts)
    assert not out.exists() and not (tmp_path / ".part-cancelled.mp4").exists()


def test_export_validation_errors(tmp_path, qapp):
    source = _make_source(tmp_path / "src.avi", frames=3, fps=10)
    base = dict(
        source_path=source,
        output_path=tmp_path / "out.mp4",
        frame_range=FrameRange(0, 3),
        fps=Fraction(10, 1),
        render_overlay=False,
    )
    with pytest.raises(ExportError):
        export_video(FakeTask(), VideoExportOptions(**{**base, "frame_range": FrameRange(0, 4)}))
    with pytest.raises(ExportError):
        export_video(FakeTask(), VideoExportOptions(**{**base, "frame_range": "bad"}))
    with pytest.raises(ExportError):
        export_video(FakeTask(), VideoExportOptions(**{**base, "output_path": tmp_path / "out.xyz"}))
    with pytest.raises(ExportError):
        export_video(FakeTask(), VideoExportOptions(**{**base, "scale": 0.0}))
    with pytest.raises(ExportError):
        export_video(
            FakeTask(),
            VideoExportOptions(**{**base, "crop": ROI(100, 80, 50, 50)}),
        )
    with pytest.raises(ExportError):
        export_video(
            FakeTask(),
            VideoExportOptions(**{**base, "output_path": tmp_path / "missing" / "out.mp4"}),
        )
    with pytest.raises(ExportError):
        export_video(
            FakeTask(),
            VideoExportOptions(**{**base, "source_path": tmp_path / "missing.avi"}),
        )
    with pytest.raises(ExportError):
        export_video(FakeTask(), object())  # type: ignore[arg-type]
    assert not list(tmp_path.glob("*.mp4"))


@pytest.mark.parametrize("ext", [".mp4", ".mov", ".avi", ".webm"])
def test_export_supported_containers_when_encoders_exist(tmp_path, qapp, ext):
    try:
        resolve_video_codec(tmp_path / f"out{ext}")
    except ExportError:
        pytest.skip(f"no encoder available for {ext}")
    source = _make_source(tmp_path / "src.avi", frames=3, width=64, height=48, fps=10)
    out = tmp_path / f"out{ext}"
    opts = VideoExportOptions(
        source_path=source,
        output_path=out,
        frame_range=FrameRange(0, 3),
        fps=Fraction(10, 1),
        scale=0.5,
        render_overlay=False,
        quality="low",
    )
    result = export_video(FakeTask(), opts)
    assert result.frames_written == 3 and out.exists() and out.stat().st_size > 0
    stream, frames = _open_info(out)
    assert len(frames) == 3
    assert (stream.width, stream.height) == (32, 24)
