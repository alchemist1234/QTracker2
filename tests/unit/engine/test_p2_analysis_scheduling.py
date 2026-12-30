"""P2 tests: precomputed video index sharing, keyframe chunking, process routing."""

from __future__ import annotations

import threading

import numpy as np
import pytest

from qtracker.core.params import AnalysisParams, DetectionMode, DetectionParams, TrackingParams
from qtracker.core.video import create_source
from qtracker.engine import analysis_runner
from qtracker.engine.analysis_runner import plan_chunks, run_analysis
from tests.fixtures.video_factory import make_av_video


class _Task:
    def __init__(self, cancel_event=None):
        self.cancel_event = cancel_event or threading.Event()
        self.progress: list[float | None] = []
        self.messages: list[str] = []

    def check_cancelled(self):
        if self.cancel_event.is_set():
            from qtracker.core.errors import OperationCancelled

            raise OperationCancelled("已取消")

    def report(self, progress, message=""):
        self.progress.append(progress)
        self.messages.append(message)


def _params() -> AnalysisParams:
    return AnalysisParams(
        detection=DetectionParams(
            mode=DetectionMode.THRESHOLD,
            threshold=128,
            min_area=5,
            max_area=5000,
            subpixel=True,
        ),
        tracking=TrackingParams(search_radius_px=15.0, max_missing_frames=3, min_confirm_frames=1),
    )


def test_plan_chunks_aligns_boundaries_to_keyframes():
    keyframes = np.arange(0, 121, 8, dtype=np.int32)
    chunks = plan_chunks(0, 100, workers=4, keyframes=keyframes)
    assert chunks[0][0] == 0 and chunks[-1][1] == 100
    for (_a_start, a_end), (b_start, _b_end) in zip(chunks, chunks[1:], strict=False):
        assert a_end == b_start
    for start, end in chunks:
        assert end > start and end - start <= 128
    key_set = set(keyframes.tolist())
    for _, end in chunks[:-1]:
        assert end in key_set
    for start, _ in chunks[1:]:
        assert start in key_set
    assert sum(end - start for start, end in chunks) == 100

    # Offset range: first boundary is the range start, inner boundaries align.
    off_chunks = plan_chunks(17, 93, workers=2, keyframes=keyframes)
    assert off_chunks[0][0] == 17 and off_chunks[-1][1] == 93
    for start, _end in off_chunks[1:]:
        assert start in key_set
    for start, end in off_chunks:
        assert end > start and end - start <= 128
    assert sum(end - start for start, end in off_chunks) == 76

    # Sparse/non-aligned keyframes still bounded and covering.
    sparse = np.array([0, 60, 120], dtype=np.int32)
    sparse_chunks = plan_chunks(0, 300, workers=4, keyframes=sparse)
    assert sparse_chunks[0][0] == 0 and sparse_chunks[-1][1] == 300
    assert all(0 < end - start <= 128 for start, end in sparse_chunks)
    assert sum(end - start for start, end in sparse_chunks) == 300


def test_should_use_process_routing(monkeypatch):
    use = analysis_runner._should_use_process
    monkeypatch.setattr(analysis_runner.os, "cpu_count", lambda: 8)
    common = {
        "default_source_factory": True,
        "worker_count": 4,
        "chunk_count": 4,
        "total_frames": 1000,
        "width": 1920,
        "height": 1080,
    }
    # With unknown available memory the conservative baseline budget keeps auto
    # on threads; explicit process remains available.
    monkeypatch.setattr(analysis_runner, "_available_memory_mb", lambda: None)
    assert use("auto", **common) is False
    assert use("thread", **common) is False
    assert use("process", **common) is True
    assert use("process", **{**common, "worker_count": 1}) is False
    assert use("process", **{**common, "default_source_factory": False}) is False
    # High available memory enables the spawn pool on capable hosts.
    monkeypatch.setattr(analysis_runner, "_available_memory_mb", lambda: 32768.0)
    assert use("auto", **common) is True
    # Memory profile retains the conservative baseline.
    monkeypatch.setenv("QTRACKER_PERFORMANCE_PROFILE", "memory")
    assert use("auto", **common) is False
    monkeypatch.delenv("QTRACKER_PERFORMANCE_PROFILE")
    # With a hypothetical lower-footprint host (or relaxed budget), auto uses
    # processes only for long enough, pixel-heavy batches.
    monkeypatch.setattr(analysis_runner, "_AUTO_PARENT_RESERVE_MB", 100.0)
    monkeypatch.setattr(analysis_runner, "_AUTO_WORKER_RSS_ESTIMATE_MB", 100.0)
    assert use("auto", **common) is True
    assert use("auto", **{**common, "total_frames": 120}) is False
    assert use("auto", **{**common, "chunk_count": 1}) is False
    # Small frames avoid spawn overhead even for long frame counts.
    assert use("auto", **{**common, "width": 96, "height": 72}) is False
    # 4K / 1080p medium batches cross the pixel-work threshold.
    assert use("auto", **{**common, "total_frames": 300, "width": 1920, "height": 1080}) is True


def test_precomputed_index_shared_without_reindexing(tmp_path):
    video = make_av_video(tmp_path / "prebuilt.mp4", width=64, height=48, frames=12, pattern="index", gop_size=4)
    source = create_source(video)
    index = source.ensure_index()
    frame_pts = source.frame_pts
    assert frame_pts is not None and frame_pts.shape[0] == index.frame_count
    source.close()

    # Wrong-length pts is ignored; valid pts enables seeking without _build_index.
    worker = create_source(video)
    try:
        worker.set_precomputed_index(index, np.arange(3, dtype=np.int64))
        assert worker.frame_pts is None
        worker.set_precomputed_index(index, frame_pts)
        assert worker.index is index
        assert worker.meta.frame_count == index.frame_count
        assert worker.frame_pts is frame_pts

        def _fail(*args, **kwargs):
            raise AssertionError("precomputed index should avoid ensure_index/_build_index")

        worker.ensure_index = _fail  # type: ignore[method-assign]
        worker._build_index = _fail  # type: ignore[method-assign]

        sub = list(worker.frames(3, 10))
        assert [f.index for f in sub] == list(range(3, 10))
        for frame in sub:
            expected = min(255, 20 + (frame.index + 1) * 20)
            assert abs(int(frame.rgb[0, 0, 0]) - expected) <= 4

        # Random access uses the shared index/pts map as well.
        for frame_index in (7, 2, 11):
            frame = worker.read_frame(frame_index)
            assert frame.index == frame_index
            expected = min(255, 20 + (frame_index + 1) * 20)
            assert abs(int(frame.rgb[0, 0, 0]) - expected) <= 4
    finally:
        worker.close()


def test_precomputed_index_vfr_preserves_times(tmp_path):
    video = make_av_video(
        tmp_path / "vfr.mkv",
        width=64,
        height=48,
        frames=8,
        pattern="index",
        vfr=True,
        gop_size=4,
    )
    builder = create_source(video)
    index = builder.ensure_index()
    frame_pts = builder.frame_pts
    builder.close()
    assert index.is_vfr and index.frame_times_s is not None

    worker = create_source(video)
    try:
        worker.set_precomputed_index(index, frame_pts)
        assert worker.meta.is_vfr is True
        frames = list(worker.frames(3, 7))
        assert [f.index for f in frames] == [3, 4, 5, 6]
        for frame in frames:
            assert frame.time_s == pytest.approx(float(index.frame_times_s[frame.index]), abs=1e-6)
    finally:
        worker.close()


@pytest.mark.parametrize("execution", ["process"])
def test_process_execution_matches_thread_and_handles_cancel(tmp_path, execution):
    video = make_av_video(tmp_path / "proc.mp4", width=96, height=72, frames=70, pattern="blobs", gop_size=8)
    params = _params()

    task = _Task()
    reference = run_analysis(_Task(), source_path=video, params=params, execution="thread", workers=2)
    result = run_analysis(task, source_path=video, params=params, execution=execution, workers=2)
    ref_csr, got_csr = reference.to_csr(), result.to_csr()
    assert set(ref_csr) == set(got_csr)
    for key in ref_csr:
        assert np.array_equal(ref_csr[key], got_csr[key]), key
    assert task.progress and task.progress[-1] == pytest.approx(1.0)
    assert any("检测中" in msg for msg in task.messages)
    assert any("读取视频索引" in msg for msg in task.messages)

    # Parent cancellation stops the process pool cleanly (no hanging workers).
    cancel_event = threading.Event()

    class _CancelAfterProgress(_Task):
        def report(self, progress, message=""):
            super().report(progress, message)
            if progress is not None and progress > 0.05:
                self.cancel_event.set()

    from qtracker.core.errors import OperationCancelled

    with pytest.raises(OperationCancelled):
        run_analysis(
            _CancelAfterProgress(cancel_event),
            source_path=video,
            params=params,
            execution="process",
            workers=2,
        )


def test_app_and_cli_call_freeze_support(monkeypatch, capsys):
    import multiprocessing

    import qtracker.app as app_module
    import qtracker.cli as cli_module

    calls = []
    monkeypatch.setattr(multiprocessing, "freeze_support", lambda: calls.append(1))
    assert cli_module.main(["--version"]) == 0
    capsys.readouterr()
    assert app_module.main(["--version"]) == 0
    capsys.readouterr()
    assert len(calls) >= 2
