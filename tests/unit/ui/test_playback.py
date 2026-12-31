from fractions import Fraction

import pytest

from qtracker.core.models import FrameRange, VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.ui.playback import PlaybackController


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeProvider:
    def __init__(self, frame_count=100):
        self.meta = VideoMeta(width=100, height=80, fps=Fraction(30, 1), frame_count=frame_count)
        self.requests = []
        self.prefetches = []
        self.clear_count = 0
        self.loop_ranges = []

    def request_frame(self, index, urgent=True):
        self.requests.append((index, urgent))

    def prefetch(self, indices):
        self.prefetches.append(list(indices))

    def clear_prefetch(self):
        self.clear_count += 1

    def set_loop_range(self, frame_range):
        self.loop_ranges.append(frame_range)


def _make(fps=30, count=100, clock=None, frame_range=None):
    clock = clock or FakeClock()
    provider = FakeProvider(count)
    tb = TimeBase(VideoMeta(width=100, height=80, fps=Fraction(fps, 1), frame_count=count))
    controller = PlaybackController(
        provider,
        lambda: tb,
        lambda: frame_range if frame_range is not None else FrameRange(0, count),
        clock=clock,
    )
    return controller, provider, clock


def test_playback_constant_speed_and_seek_step(qapp):
    controller, provider, clock = _make(fps=30, count=100)
    frames = []
    playing = []
    controller.sig_frame_changed.connect(frames.append)
    controller.sig_playing_changed.connect(playing.append)
    assert controller.playing is False

    controller.play()
    assert controller.playing is True and playing == [True]
    clock.advance(1.0)
    controller.on_tick()
    assert frames == [30]
    assert controller.current_frame == 30
    assert (30, True) in provider.requests
    # same time no duplicate
    controller.on_tick()
    assert frames == [30]

    controller.set_speed(2.0)
    assert controller.speed == 2.0
    clock.advance(0.5)
    controller.on_tick()
    assert frames[-1] == 60
    controller.set_speed(0.5)
    clock.advance(1.0)
    controller.on_tick()
    assert frames[-1] == 75

    controller.pause()
    assert controller.playing is False and playing[-1] is False
    controller.step(2)
    assert frames[-1] == 77 and controller.current_frame == 77
    controller.step(-100)
    assert controller.current_frame == 0
    controller.seek(999)
    assert controller.current_frame == 99 and frames[-1] == 99
    controller.seek(-5)
    assert controller.current_frame == 0

    # invalid speed raises
    with pytest.raises(ValueError):
        controller.set_speed(0)
    with pytest.raises(ValueError):
        controller.set_speed(-1)
    with pytest.raises(ValueError):
        controller.set_speed(float("nan"))


def test_playback_stop_at_end_and_loop(qapp):
    controller, provider, clock = _make(fps=10, count=10, frame_range=FrameRange(2, 8))
    frames = []
    playing = []
    controller.sig_frame_changed.connect(frames.append)
    controller.sig_playing_changed.connect(playing.append)
    controller.seek(2)
    frames.clear()
    controller.play()
    clock.advance(10.0)
    controller.on_tick()
    assert controller.playing is False
    assert frames[-1] == 9
    assert playing[-1] is False
    assert controller.current_frame == 9
    # paused on_tick does nothing
    frames.clear()
    controller.on_tick()
    assert frames == []

    # loop mode wraps within range
    controller.set_loop(True, FrameRange(2, 6))
    controller.seek(2)
    frames.clear()
    controller.play()
    clock.advance(4.2)  # 42 frames -> 42 % 4 = 2 -> frame 4
    controller.on_tick()
    assert controller.playing is True
    assert controller.current_frame in (2, 3, 4, 5)
    assert frames
    controller.set_loop(False)
    clock.advance(100)
    controller.on_tick()
    assert controller.playing is False


def test_playback_loop_wrap_exact(qapp):
    controller, provider, clock = _make(fps=10, count=20, frame_range=FrameRange(0, 10))
    controller.set_loop(True, FrameRange(2, 7))  # frames 2..6, span 5
    controller.seek(2)
    frames = []
    controller.sig_frame_changed.connect(frames.append)
    controller.play()
    clock.advance(0.5)  # 5 frames advance -> wraps to current frame 2 (deduplicated)
    controller.on_tick()
    assert controller.current_frame == 2 and frames == []
    assert controller.playing is True
    clock.advance(0.1)  # +1 frame -> frame 3
    controller.on_tick()
    assert controller.current_frame == 3 and frames == [3]


def test_playback_prefetch_calls_and_latest_requests(qapp):
    controller, provider, clock = _make(fps=30, count=200)
    frames = []
    controller.sig_frame_changed.connect(frames.append)
    controller.play()
    clock.advance(0.5)  # target 15
    controller.on_tick()
    controller.on_tick()  # same target no new request
    clock.advance(1.0)  # target 45
    controller.on_tick()
    req_frames = [f for f, _ in provider.requests]
    # latest requests are monotonic, no duplicate accumulation for same target
    assert req_frames == [15, 45]
    assert frames == [15, 45]
    assert len(provider.prefetches) >= 1
    assert all(len(batch) >= 12 for batch in provider.prefetches)
    # seek clears prefetch and requests target
    clears_before = provider.clear_count
    controller.seek(100)
    assert provider.clear_count > clears_before
    assert provider.requests[-1][0] == 100
    controller.pause()
    assert provider.clear_count > clears_before


def test_playback_empty_no_meta_and_shutdown(qapp):
    clock = FakeClock()

    class EmptyProvider:
        meta = None

        def request_frame(self, index, urgent=True):
            raise AssertionError("should not request")

    controller = PlaybackController(
        EmptyProvider(),
        lambda: None,
        lambda: None,
        clock=clock,
    )
    controller.play()
    assert controller.playing is False
    controller.on_tick()
    controller.seek(5)
    controller.step(1)
    controller.shutdown()
    assert controller.playing is False

    controller2, provider, clock2 = _make()
    playing = []
    controller2.sig_playing_changed.connect(playing.append)
    controller2.play()
    assert controller2.playing
    controller2.shutdown()
    assert not controller2.playing
    assert playing[-1] is False


def test_playback_loop_modes_and_full_navigation(qapp):
    from qtracker.ui.playback import LoopMode

    controller, _provider, clock = _make(fps=10, count=10, frame_range=FrameRange(2, 6))
    # Paused navigation is never restricted to analysis range.
    controller.seek(9)
    assert controller.current_frame == 9
    # off: stop at full-video end
    controller.set_loop_mode(LoopMode.OFF)
    controller.seek(2)
    controller.play()
    clock.advance(10.0)
    controller.on_tick()
    assert controller.playing is False and controller.current_frame == 9
    # all: loops over full video
    controller.set_loop_mode(LoopMode.ALL)
    controller.seek(8)
    controller.play()
    clock.advance(0.3)  # 3 frames -> wraps 11 % 10 = 1
    controller.on_tick()
    assert controller.playing is True
    assert controller.current_frame == 1
    # selected: loops only analysis range 2..5
    controller.set_loop_mode(LoopMode.SELECTED)
    controller.seek(2)
    clock.advance(0.4)  # 4 frames from 2 -> 6 % 4 -> 2
    controller.on_tick()
    assert controller.current_frame == 2
    controller.pause()


def test_playback_selected_loop_starts_in_range_and_falls_back_when_cleared(qapp):
    from qtracker.ui.playback import LoopMode

    clock = FakeClock()
    provider = FakeProvider(10)
    tb = TimeBase(VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=10))
    current = {"range": FrameRange(2, 6)}
    controller = PlaybackController(provider, lambda: tb, lambda: current["range"], clock=clock)
    frames = []
    controller.sig_frame_changed.connect(frames.append)
    controller.set_loop_mode(LoopMode.SELECTED)
    controller.seek(9)
    frames.clear()
    controller.play()
    assert controller.current_frame == 2
    assert frames == [2]
    assert controller.loop_mode == LoopMode.SELECTED
    # Clearing the range while selected loop is active falls back to off/full video.
    current["range"] = None
    controller.on_tick()
    assert controller.loop_mode == LoopMode.OFF
    controller.pause()
    controller.set_loop_mode(LoopMode.SELECTED)
    assert controller.loop_mode == LoopMode.OFF


def test_playback_selected_loop_range_edit_keeps_or_restarts_frame(qapp):
    from qtracker.ui.playback import LoopMode

    clock = FakeClock()
    provider = FakeProvider(20)
    tb = TimeBase(VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=20))
    current = {"range": FrameRange(2, 10)}
    controller = PlaybackController(provider, lambda: tb, lambda: current["range"], clock=clock)
    frames = []
    controller.sig_frame_changed.connect(frames.append)
    controller.set_loop_mode(LoopMode.SELECTED)
    controller.seek(5)
    controller.play()
    clock.advance(0.2)  # advance 2 frames -> 7
    controller.on_tick()
    assert controller.current_frame == 7
    frames.clear()
    # New range still contains the current frame: keep frame and continue smoothly.
    current["range"] = FrameRange(3, 12)
    controller.sync_loop_range()
    assert controller.current_frame == 7
    assert frames == []
    clock.advance(0.1)
    controller.on_tick()
    assert controller.current_frame == 8
    assert controller.playing is True
    # New range excludes the current frame: restart from the new start frame.
    frames.clear()
    current["range"] = FrameRange(1, 7)
    controller.sync_loop_range()
    assert controller.current_frame == 1
    assert frames == [1]
    assert controller.playing is True
    clock.advance(0.1)
    controller.on_tick()
    assert controller.current_frame == 2
    controller.pause()


def test_playback_loop_cache_sync_and_prefetch_reset(qapp):
    from qtracker.ui.playback import LoopMode

    clock = FakeClock()
    provider = FakeProvider(12)
    tb = TimeBase(VideoMeta(width=100, height=80, fps=Fraction(10, 1), frame_count=12))
    current = {"range": FrameRange(2, 6)}
    controller = PlaybackController(provider, lambda: tb, lambda: current["range"], clock=clock)
    controller.set_loop_mode(LoopMode.ALL)
    assert provider.loop_ranges[-1] == FrameRange(0, 12)
    controller.set_loop_mode(LoopMode.SELECTED)
    assert provider.loop_ranges[-1] == FrameRange(2, 6)
    # Paused range edit updates the cached loop range and clears stale prefetch state.
    current["range"] = FrameRange(3, 7)
    clears = provider.clear_count
    controller.sync_loop_range()
    assert provider.loop_ranges[-1] == FrameRange(3, 7)
    assert provider.clear_count > clears
    assert controller._last_prefetch_frame is None and controller._last_prefetch_time < 0
    # Playing: speed and range changes reset prefetch and keep the frame when still inside.
    controller.seek(4)
    controller.play()
    clock.advance(0.1)
    controller.on_tick()
    frame_before = controller.current_frame
    clears = provider.clear_count
    controller.set_speed(2.0)
    assert provider.clear_count > clears
    assert controller._last_prefetch_frame is None and controller._last_prefetch_time < 0
    current["range"] = FrameRange(2, 9)
    clears = provider.clear_count
    controller.sync_loop_range()
    assert provider.loop_ranges[-1] == FrameRange(2, 9)
    assert provider.clear_count > clears
    assert controller._last_prefetch_frame is None
    assert controller.current_frame == frame_before
    # Switching loop off cancels the provider loop-range cache request.
    controller.set_loop_mode(LoopMode.OFF)
    assert provider.loop_ranges[-1] is None
    controller.pause()
