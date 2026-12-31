import threading
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from qtracker.core.errors import DecodeError, OperationCancelled
from qtracker.core.models import FrameRange, VideoMeta
from qtracker.core.video.source import Frame, VideoIndex, VideoSource
from qtracker.engine.frame_provider import FrameProvider
from qtracker.engine.tasks import TaskManager
from tests.fixtures.video_factory import make_av_video


def _expected_intensity(frame_index: int) -> int:
    return min(255, 20 + (frame_index + 1) * 20)


@pytest.fixture
def provider_bundle(qapp):
    manager = TaskManager(max_workers=2)
    provider = FrameProvider(task_manager=manager)
    yield provider, manager
    provider.shutdown()
    manager.shutdown()


def test_open_request_cache_and_failures(qapp, qtbot, tmp_path, provider_bundle):
    provider, manager = provider_bundle
    ready, failed = [], []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g, a)))
    provider.sig_frame_failed.connect(lambda i, g, m: failed.append((i, g, m)))

    video = make_av_video(tmp_path / "a.mp4", width=48, height=32, frames=12, fps=Fraction(10, 1), gop_size=4)
    meta = provider.open_source(video)
    assert meta.width == 48 and meta.height == 32 and meta.frame_count == 12
    generation = provider.generation
    assert generation == 1
    assert provider.source_path == video

    provider.request_frame(3)
    qtbot.waitUntil(lambda: any(i == 3 and g == generation for i, g, _ in ready), timeout=5000)
    frame = next(arr for i, g, arr in ready if i == 3 and g == generation)
    assert frame.shape == (32, 48, 3)
    assert frame.dtype == np.uint8
    assert abs(int(frame[0, 0, 0]) - _expected_intensity(3)) <= 4
    assert not frame.flags.writeable
    assert provider.get_cached(3) is not None

    # Cache hit emits immediately
    ready.clear()
    provider.request_frame(3)
    qtbot.waitUntil(lambda: len(ready) == 1, timeout=1000)
    assert ready[0][0] == 3 and ready[0][1] == generation

    # Out of range / negative / non-int fail cleanly
    failed.clear()
    provider.request_frame(99)
    provider.request_frame(-1)
    provider.request_frame("bad")  # type: ignore[arg-type]
    qtbot.waitUntil(lambda: len(failed) >= 3, timeout=2000)
    assert any("超出" in message for _, _, message in failed)
    assert any("不能为负" in message for _, _, message in failed)
    assert any("整数" in message for _, _, message in failed)

    # Invalid source raises and keeps previous state
    with pytest.raises(DecodeError):
        provider.open_source(tmp_path / "missing.mp4")
    assert provider.generation == generation
    assert provider.meta is not None and provider.meta.frame_count == 12

    provider.shutdown()
    qtbot.waitUntil(lambda: not provider._worker_thread.is_alive(), timeout=3000)


def test_prefetch_fills_cache_without_emitting_ready(qapp, qtbot, tmp_path, provider_bundle):
    provider, manager = provider_bundle
    video = make_av_video(tmp_path / "a.mp4", width=48, height=32, frames=12, gop_size=4)
    provider.open_source(video)
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g)))
    ready.clear()

    provider.prefetch([1, 2, 4, 5])
    qtbot.waitUntil(lambda: all(provider.cache.contains(index) for index in (1, 2, 4, 5)), timeout=5000)
    assert ready == []
    assert provider.get_cached(2) is not None

    provider.clear_prefetch()
    provider.request_frame(2)
    qtbot.waitUntil(lambda: any(i == 2 for i, _ in ready), timeout=1000)


def test_urgent_requests_latest_wins(qapp, qtbot, tmp_path, provider_bundle):
    provider, manager = provider_bundle
    video = make_av_video(tmp_path / "a.mp4", width=80, height=60, frames=24, gop_size=4)
    provider.open_source(video)
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g)))
    ready.clear()
    for index in [10, 2, 21, 4, 17]:
        provider.request_frame(index)
    qtbot.waitUntil(lambda: any(i == 17 for i, _ in ready), timeout=5000)
    # Latest request must eventually be delivered (older ones may or may not be skipped)
    assert provider.cache.contains(17)


def test_index_task_updates_meta_for_cfr_and_vfr(qapp, qtbot, tmp_path, provider_bundle):
    provider, manager = provider_bundle
    meta_signals = []
    provider.sig_meta_updated.connect(lambda m, idx: meta_signals.append((m, idx)))

    cfr = make_av_video(tmp_path / "cfr.mp4", width=48, height=32, frames=8, gop_size=4)
    meta = provider.open_source(cfr)
    assert meta.frame_count == 8
    qtbot.waitUntil(lambda: provider.index is not None, timeout=5000)
    assert provider.index.frame_count == 8
    assert provider.index.is_vfr is False
    assert provider.meta.frame_count == 8
    qtbot.waitUntil(lambda: bool(meta_signals), timeout=2000)

    vfr = make_av_video(tmp_path / "vfr.mkv", width=48, height=32, frames=8, pattern="index", vfr=True, gop_size=4)
    meta2 = provider.open_source(vfr)
    generation = provider.generation
    assert meta2.frame_count is None
    qtbot.waitUntil(
        lambda: provider.index is not None and provider.generation == generation and provider.meta.frame_count == 8,
        timeout=5000,
    )
    assert provider.meta.is_vfr is True
    assert provider.index.is_vfr is True
    assert provider.index.frame_count == 8

    provider.request_frame(4)
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g, a)))
    qtbot.waitUntil(lambda: any(i == 4 and g == generation for i, g, _ in ready), timeout=5000)


def test_index_fallback_without_task_manager(qapp, qtbot, tmp_path):
    provider = FrameProvider(task_manager=None)
    try:
        signals = []
        provider.sig_meta_updated.connect(lambda m, idx: signals.append((m, idx)))
        video = make_av_video(tmp_path / "a.mp4", width=48, height=32, frames=6, gop_size=3)
        provider.open_source(video)
        qtbot.waitUntil(lambda: provider.index is not None, timeout=5000)
        assert provider.index.frame_count == 6
        qtbot.waitUntil(lambda: bool(signals), timeout=2000)
    finally:
        provider.shutdown()
        qtbot.waitUntil(lambda: not provider._worker_thread.is_alive(), timeout=3000)


def test_open_new_source_clears_cache_and_generation_filters(qapp, qtbot, tmp_path):
    video_a = make_av_video(tmp_path / "a.mp4", width=48, height=32, frames=6, pattern="index")
    video_b = make_av_video(tmp_path / "b.mp4", width=48, height=32, frames=6, pattern="corners")
    manager = TaskManager(max_workers=2)
    provider = FrameProvider(task_manager=manager)
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g, a.copy())))
    try:
        provider.open_source(video_a)
        gen_a = provider.generation
        provider.request_frame(0)
        qtbot.waitUntil(lambda: any(g == gen_a for _, g, _ in ready), timeout=5000)
        # frame A is uniform ~40
        arr_a = next(arr for _, g, arr in ready if g == gen_a)
        assert abs(int(arr_a[0, 0, 0]) - 40) <= 4

        provider.open_source(video_b)
        gen_b = provider.generation
        assert gen_b > gen_a
        assert provider.get_cached(0) is None
        ready.clear()
        provider.request_frame(0)
        qtbot.waitUntil(lambda: any(g == gen_b for _, g, _ in ready), timeout=5000)
        assert all(g == gen_b for _, g, _ in ready)
        arr_b = next(arr for _, g, arr in ready if g == gen_b)
        # corners pattern: top-right quadrant ~110
        assert abs(int(arr_b[0, 47, 0]) - 110) <= 15
    finally:
        provider.shutdown()
        manager.shutdown()


class _BlockingSource(VideoSource):
    def __init__(self, path, started: threading.Event, gate: threading.Event):
        self.path = Path(path)
        self._started = started
        self._gate = gate
        self.meta = VideoMeta(width=4, height=4, fps=Fraction(10, 1), frame_count=5)
        self._index = None
        self.closed = False

    def ensure_index(self, *, cancel=None, progress=None):
        return VideoIndex(5, np.array([0], dtype=np.int32), None, None, False)

    def frames(self, start=0, end=None, step=1, *, cancel=None):
        for index in range(start, end if end is not None else 5, step):
            yield self.read_frame(index)

    def read_frame(self, index):
        self._started.set()
        self._gate.wait(3.0)
        value = 50 if self.path.name.startswith("a") else 150
        return Frame(index, np.full((4, 4, 3), value, dtype=np.uint8))

    def close(self):
        self.closed = True


def test_inflight_old_generation_frame_is_discarded(qapp, qtbot):
    started = threading.Event()
    gate = threading.Event()

    def factory(path):
        return _BlockingSource(path, started, gate)

    provider = FrameProvider(task_manager=None, source_factory=factory)
    ready, failed = [], []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g, a.copy())))
    provider.sig_frame_failed.connect(lambda i, g, m: failed.append((i, g, m)))
    try:
        provider.open_source("a.mp4")
        gen_a = provider.generation
        provider.request_frame(0)
        qtbot.waitUntil(started.is_set, timeout=2000)

        provider.open_source("b.mp4")
        gen_b = provider.generation
        assert gen_b > gen_a
        ready.clear()
        provider.request_frame(0)
        gate.set()
        qtbot.waitUntil(lambda: any(g == gen_b for _, g, _ in ready), timeout=5000)
        assert all(g != gen_a for _, g, _ in ready)
        arr_b = next(arr for _, g, arr in ready if g == gen_b)
        assert int(arr_b[0, 0, 0]) == 150
        assert failed == []
    finally:
        gate.set()
        provider.shutdown()
        qtbot.waitUntil(lambda: not provider._worker_thread.is_alive(), timeout=3000)


def test_provider_shutdown_idempotent(qapp, qtbot, tmp_path):
    provider = FrameProvider(task_manager=TaskManager(max_workers=1))
    try:
        video = make_av_video(tmp_path / "a.mp4", width=32, height=32, frames=3)
        provider.open_source(video)
        provider.request_frame(0)
        provider.shutdown()
        qtbot.waitUntil(lambda: not provider._worker_thread.is_alive(), timeout=3000)
        provider.shutdown()  # idempotent
    finally:
        provider.shutdown()


class _FakeFrameSource(VideoSource):
    def __init__(self, path, calls: dict, *, delay: float = 0.0):
        self.path = Path(path)
        self._calls = calls
        self._delay = float(delay)
        self.meta = VideoMeta(width=24, height=24, fps=Fraction(10, 1), frame_count=12)
        self._index = None
        self.closed = False

    def ensure_index(self, *, cancel=None, progress=None):
        return VideoIndex(12, np.array([0], dtype=np.int32), None, None, False)

    def frames(self, start=0, end=None, step=1, *, cancel=None):
        stop = 12 if end is None else int(end)
        for index in range(int(start), stop, int(step)):
            if cancel is not None and cancel.is_set():
                raise OperationCancelled("cancelled")
            if self._delay:
                import time

                time.sleep(self._delay)
            self._calls["frames"] = self._calls.get("frames", 0) + 1
            yield self._make_frame(index)

    def read_frame(self, index):
        self._calls["read_frame"] = self._calls.get("read_frame", 0) + 1
        return self._make_frame(int(index))

    def _make_frame(self, index: int) -> Frame:
        value = (int(index) * 13 + 7) % 256
        return Frame(int(index), np.full((24, 24, 3), value, dtype=np.uint8))

    def close(self):
        self.closed = True


def test_loop_range_warms_compressed_cache_and_hits_skip_source_decode(qapp, qtbot):
    calls: dict[str, int] = {}
    provider = FrameProvider(task_manager=None, cache_mb=64, source_factory=lambda p: _FakeFrameSource(p, calls))
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append((i, g, a)))
    try:
        provider.open_source("fake.mp4")
        raw_bytes = provider.cache.max_bytes
        compressed_bytes = provider.compressed_cache.max_bytes
        assert raw_bytes + compressed_bytes == 64 * 1024 * 1024
        provider.set_loop_range(FrameRange(3, 8))
        qtbot.waitUntil(
            lambda: all(provider.compressed_cache.contains(i) for i in range(3, 8)),
            timeout=5000,
        )
        assert provider.compressed_cache.stats().entries == 5
        assert calls.get("read_frame", 0) == 0
        assert not provider.cache.contains(4)
        # A compressed hit is decompressed on the worker without calling source.read_frame().
        provider.request_frame(4)
        qtbot.waitUntil(lambda: any(i == 4 for i, _, _ in ready), timeout=3000)
        assert calls.get("read_frame", 0) == 0
        assert provider.get_cached(4) is not None
        expected = (4 * 13 + 7) % 256
        assert int(ready[-1][2][0, 0, 0]) == expected
        # Prefetch also promotes a compressed frame into raw cache without emitting ready.
        ready.clear()
        provider.cache.invalidate()
        provider.prefetch([5])
        qtbot.waitUntil(lambda: provider.cache.contains(5), timeout=3000)
        assert ready == []
        assert calls.get("read_frame", 0) == 0
        provider.set_loop_range(None)
        assert provider.loop_range is None
        qtbot.waitUntil(lambda: provider._warm_thread is None, timeout=3000)
    finally:
        provider.shutdown()


def test_loop_range_change_cancels_previous_warm_and_clear_invalidates(qapp, qtbot):
    calls: dict[str, int] = {}
    provider = FrameProvider(
        task_manager=None,
        cache_mb=64,
        source_factory=lambda p: _FakeFrameSource(p, calls, delay=0.02),
    )
    try:
        provider.open_source("fake.mp4")
        provider.set_loop_range(FrameRange(0, 12))
        qtbot.waitUntil(lambda: calls.get("frames", 0) >= 1, timeout=3000)
        provider.set_loop_range(FrameRange(6, 10))
        assert provider.loop_range == FrameRange(6, 10)
        qtbot.waitUntil(
            lambda: all(provider.compressed_cache.contains(i) for i in range(6, 10)),
            timeout=5000,
        )
        qtbot.waitUntil(lambda: provider._warm_thread is None, timeout=3000)
        provider.clear()
        assert provider.loop_range is None
        assert not any(provider.compressed_cache.contains(i) for i in range(6, 10))
        assert provider.compressed_cache.stats().entries == 0
    finally:
        provider.shutdown()


def test_warm_stops_when_frame_cannot_fit_budget_and_retries_after_budget_change(qapp, qtbot):
    calls: dict[str, int] = {}
    provider = FrameProvider(task_manager=None, cache_mb=64, source_factory=lambda p: _FakeFrameSource(p, calls))
    try:
        provider.open_source("fake.mp4")
        provider.compressed_cache.set_budget(0)
        provider.set_loop_range(FrameRange(0, 12))
        qtbot.waitUntil(lambda: provider._warm_thread is None, timeout=3000)
        assert calls.get("frames", 0) == 1
        frames_after_first = calls.get("frames", 0)
        provider.set_loop_range(FrameRange(0, 12))
        qtbot.waitUntil(lambda: provider._warm_thread is None, timeout=1000)
        assert calls.get("frames", 0) == frames_after_first
        provider.set_cache_budget(64)
        provider.set_loop_range(FrameRange(0, 12))
        qtbot.waitUntil(
            lambda: all(provider.compressed_cache.contains(i) for i in range(12)),
            timeout=5000,
        )
    finally:
        provider.shutdown()


def test_decode_worker_survives_compressed_cache_decode_error(qapp, qtbot, monkeypatch):
    calls: dict[str, int] = {}
    provider = FrameProvider(task_manager=None, cache_mb=64, source_factory=lambda p: _FakeFrameSource(p, calls))
    ready = []
    provider.sig_frame_ready.connect(lambda i, g, a: ready.append(i))
    try:
        provider.open_source("fake.mp4")
        original_get = provider.compressed_cache.get
        failures = {"left": 1}

        def broken_get(index):
            if failures["left"] > 0:
                failures["left"] -= 1
                raise RuntimeError("corrupt compressed frame")
            return original_get(index)

        monkeypatch.setattr(provider.compressed_cache, "get", broken_get)
        provider.request_frame(2)
        qtbot.waitUntil(lambda: 2 in ready, timeout=3000)
        assert provider._worker_thread.is_alive()
        assert calls.get("read_frame", 0) == 1
        provider.request_frame(3)
        qtbot.waitUntil(lambda: 3 in ready, timeout=3000)
        assert provider._worker_thread.is_alive()
    finally:
        provider.shutdown()
