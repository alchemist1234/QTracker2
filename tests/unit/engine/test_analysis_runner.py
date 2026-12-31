import threading

import numpy as np
import pytest

from qtracker.core.errors import CoreValidationError, FrameOutOfRangeError, OperationCancelled
from qtracker.core.models import ROI, FrameRange, TrackSet
from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams
from qtracker.engine.analysis_runner import plan_chunks, run_analysis, run_autotune, run_preview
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


def _params(**kwargs) -> AnalysisParams:
    detection_kwargs = {
        "mode": DetectionMode.THRESHOLD,
        "threshold": 128,
        "min_area": 5,
        "max_area": 5000,
        "subpixel": True,
    }
    detection_kwargs.update(kwargs.pop("detection", {}))
    return AnalysisParams(detection=DetectionParams(**detection_kwargs), **kwargs)


def _make_analysis_video(path, frames=5) -> str:
    # Moving bright disks; pattern "blobs" draws 3 moving circles per frame.
    make_video(path, width=120, height=90, frame_count=frames, fps=10, pattern="blobs", fourcc="MJPG")
    return str(path)


def test_plan_chunks_bounds_and_coverage():
    assert plan_chunks(0, 0) == []
    assert plan_chunks(5, 5) == []
    with pytest.raises(CoreValidationError):
        plan_chunks(-1, 10)

    chunks = plan_chunks(0, 100, workers=4)
    assert chunks[0][0] == 0 and chunks[-1][1] == 100
    for (_a_start, a_end), (b_start, _b_end) in zip(chunks, chunks[1:], strict=False):
        assert a_end == b_start
    assert all(0 < end - start <= 128 for start, end in chunks)
    assert len(chunks) <= 4 * 4

    chunks = plan_chunks(0, 1000, workers=8)
    assert chunks[0][0] == 0 and chunks[-1][1] == 1000
    assert all(end - start <= 128 for start, end in chunks)
    assert len(chunks) <= 8 * 4
    assert sum(end - start for start, end in chunks) == 1000

    chunks = plan_chunks(0, 10000, workers=8)
    assert len(chunks) <= 32
    assert sum(end - start for start, end in chunks) == 10000
    assert chunks[-1][1] == 10000

    chunks = plan_chunks(100, 130, workers=2)
    assert chunks == [(100, 130)]


def test_run_preview_mask_and_detection(tmp_path):
    video = _make_analysis_video(tmp_path / "preview.avi", frames=3)
    task = FakeTask()
    preview = run_preview(task, source_path=video, frame_index=0, params=_params())
    assert preview.frame == 0
    assert preview.mask is not None and preview.mask.ndim == 2
    assert preview.mask.shape == (90, 120)
    assert len(preview.detections) == 3
    assert preview.elapsed_ms >= 0
    assert task.progress and task.progress[-1] == 1.0

    preview_no_mask = run_preview(FakeTask(), source_path=video, frame_index=1, params=_params(), include_mask=False)
    assert preview_no_mask.mask is None
    assert len(preview_no_mask.detections) == 3

    with pytest.raises(FrameOutOfRangeError):
        run_preview(FakeTask(), source_path=video, frame_index=99, params=_params())
    with pytest.raises(CoreValidationError):
        run_preview(FakeTask(), source_path=video, frame_index=-1, params=_params())
    event = threading.Event()
    event.set()
    with pytest.raises(OperationCancelled):
        run_preview(FakeTask(event), source_path=video, frame_index=0, params=_params())


def test_run_analysis_integration_tracks_and_frame_range(tmp_path):
    video = _make_analysis_video(tmp_path / "analysis.avi", frames=5)
    params = _params(tracking={"search_radius_px": 12, "max_missing_frames": 3})
    task = FakeTask()
    tracks = run_analysis(task, source_path=video, params=params)
    assert isinstance(tracks, TrackSet)
    tracks.validate()
    assert len(tracks) == 3
    assert tracks.ids() == [1, 2, 3]
    assert tracks.next_id == 4
    for track in tracks:
        assert track.frames.tolist() == [0, 1, 2, 3, 4]
        # synthetic disks move +2 px per frame
        assert track.xs[-1] - track.xs[0] == pytest.approx(8.0, abs=1.5)
    assert task.progress and task.progress[-1] == 1.0
    assert any("检测" in msg for msg in task.messages)

    # Frame range restricts output frames
    range_params = params.model_copy(update={"frame_range": FrameRange(1, 4)})
    range_tracks = run_analysis(FakeTask(), source_path=video, params=range_params)
    assert len(range_tracks) == 3
    for track in range_tracks:
        assert track.frames.tolist() == [1, 2, 3]

    # ROI filters out particles outside the rectangle
    roi_params = params.model_copy(update={"roi": ROI(0, 0, 45, 90)})
    roi_tracks = run_analysis(FakeTask(), source_path=video, params=roi_params)
    assert 1 <= len(roi_tracks) <= 3

    # Output is deterministic across worker counts
    one = run_analysis(FakeTask(), source_path=video, params=params, workers=1)
    many = run_analysis(FakeTask(), source_path=video, params=params, workers=4)
    a, b = one.to_csr(), many.to_csr()
    for key in a:
        assert np.array_equal(a[key], b[key]), key


def test_run_analysis_validation_and_cancel(tmp_path):
    video = _make_analysis_video(tmp_path / "analysis.avi", frames=4)
    params = _params()
    with pytest.raises(CoreValidationError):
        run_analysis(FakeTask(), source_path=video, params="bad")  # type: ignore[arg-type]

    bad_range = params.model_copy(update={"frame_range": FrameRange(0, 99)})
    with pytest.raises(CoreValidationError):
        run_analysis(FakeTask(), source_path=video, params=bad_range)

    bad_roi = params.model_copy(update={"roi": ROI(100, 70, 50, 50)})
    with pytest.raises(CoreValidationError):
        run_analysis(FakeTask(), source_path=video, params=bad_roi)

    # Cancel triggered after some detection progress
    event = threading.Event()

    class CancellingTask(FakeTask):
        def report(self, progress, message=""):
            super().report(progress, message)
            if progress is not None and progress > 0.05:
                self.cancel_event.set()

    with pytest.raises(OperationCancelled):
        run_analysis(CancellingTask(event), source_path=video, params=params)

    # Pre-cancelled task stops immediately
    pre = threading.Event()
    pre.set()
    with pytest.raises(OperationCancelled):
        run_analysis(FakeTask(pre), source_path=video, params=params)


def test_run_analysis_empty_detections_returns_empty_trackset(tmp_path):
    video = _make_analysis_video(tmp_path / "analysis.avi", frames=2)
    params = _params(detection={"threshold": 254})
    tracks = run_analysis(FakeTask(), source_path=video, params=params)
    assert len(tracks) == 0
    assert tracks.next_id == 1


def test_run_autotune_samples_only_within_frame_range(tmp_path, monkeypatch):
    import qtracker.engine.analysis_runner as runner

    video = _make_analysis_video(tmp_path / "autotune.avi", frames=10)
    captured = {}

    def fake_autotune(frames_rgb, **kwargs):
        captured["count"] = len(frames_rgb)
        captured["frame_indices"] = list(kwargs.get("frame_indices") or [])
        return {"ok": True}

    monkeypatch.setattr(runner, "autotune_parameters", fake_autotune)
    params = _params(frame_range=FrameRange(3, 8))
    result = run_autotune(FakeTask(), source_path=video, base_params=params)
    assert result == {"ok": True}
    assert captured["frame_indices"] and all(3 <= i < 8 for i in captured["frame_indices"])
    assert captured["count"] == len(captured["frame_indices"])

    captured.clear()
    run_autotune(FakeTask(), source_path=video, base_params=params, frame_indices=[0, 4, 9])
    assert captured["frame_indices"] == [4]

    captured.clear()
    run_autotune(FakeTask(), source_path=video, base_params=params, frame_indices=[0, 9])
    assert captured["frame_indices"] == [3]
