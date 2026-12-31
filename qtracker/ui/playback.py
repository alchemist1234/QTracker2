"""Real-time playback controller for the frame provider."""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Callable
from enum import StrEnum

from PySide6.QtCore import QObject, QTimer, Signal

from qtracker.core.models import FrameRange
from qtracker.core.timebase import TimeBase


class LoopMode(StrEnum):
    OFF = "off"
    ALL = "all"
    SELECTED = "selected"


class PlaybackController(QObject):
    sig_frame_changed = Signal(int)
    sig_playing_changed = Signal(bool)

    def __init__(
        self,
        provider,
        timebase_provider: Callable[[], TimeBase | None],
        frame_range_provider: Callable[[], FrameRange | None],
        parent: QObject | None = None,
        *,
        clock: Callable[[], float] | None = None,
        timer_interval_ms: int = 15,
    ):
        super().__init__(parent)
        self._provider = provider
        self._timebase_provider = timebase_provider
        self._frame_range_provider = frame_range_provider
        self._clock = clock
        self._playing = False
        self._speed = 1.0
        self._loop_mode = LoopMode.OFF
        self._loop_range_override: FrameRange | None = None
        self._selected_loop_range: FrameRange | None = None
        self._current_frame = 0
        self._anchor_time = 0.0
        self._anchor_frame = 0
        self._last_requested: int | None = None
        self._last_prefetch_time = -1e9
        self._last_prefetch_frame: int | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(max(1, int(timer_interval_ms)))
        self._timer.timeout.connect(self.on_tick)

    # ----- properties ----------------------------------------------------
    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def current_frame(self) -> int:
        return self._current_frame

    @property
    def loop(self) -> bool:
        return self._loop_mode != LoopMode.OFF

    @property
    def loop_mode(self) -> LoopMode:
        return self._loop_mode

    def _now(self) -> float:
        if self._clock is not None:
            return float(self._clock())
        return time.monotonic()

    # ----- env helpers ---------------------------------------------------
    def _video_range(self) -> FrameRange | None:
        try:
            tb = self._timebase_provider()
        except Exception:
            tb = None
        if tb is not None and tb.meta.frame_count is not None and tb.meta.frame_count > 0:
            try:
                return FrameRange(0, int(tb.meta.frame_count))
            except Exception:
                return None
        meta = getattr(self._provider, "meta", None)
        if meta is not None and getattr(meta, "frame_count", None):
            try:
                if int(meta.frame_count) > 0:
                    return FrameRange(0, int(meta.frame_count))
            except Exception:
                pass
        return None

    def _analysis_range(self) -> FrameRange | None:
        try:
            frame_range = self._frame_range_provider()
        except Exception:
            frame_range = None
        if isinstance(frame_range, FrameRange) and frame_range.count > 0:
            video = self._video_range()
            if video is not None:
                return frame_range.intersect(video)
            return frame_range
        return None

    def _active_range(self) -> FrameRange | None:
        video = self._video_range()
        if self._loop_mode == LoopMode.OFF:
            return video
        if self._loop_mode == LoopMode.ALL:
            return video
        selected = self._loop_range_override or self._analysis_range()
        if selected is None:
            self._loop_mode = LoopMode.OFF
            return video
        return selected

    def _current_timebase(self) -> TimeBase | None:
        try:
            tb = self._timebase_provider()
        except Exception:
            return None
        return tb if isinstance(tb, TimeBase) else None

    def _fps(self, tb: TimeBase | None) -> float:
        if tb is not None and tb.fps > 0:
            return float(tb.fps)
        meta = getattr(self._provider, "meta", None)
        if meta is not None and getattr(meta, "fps", 0) > 0:
            return float(meta.fps)
        return 0.0

    def _clamp_to_range(self, frame: int, frame_range: FrameRange | None) -> int:
        frame = int(frame)
        if frame_range is not None:
            return max(frame_range.start, min(frame, frame_range.end - 1))
        if frame < 0:
            return 0
        return frame

    def _request_provider_frame(self, frame: int) -> None:
        request = getattr(self._provider, "request_frame", None)
        if callable(request):
            try:
                request(int(frame), urgent=True)
            except TypeError:
                with contextlib.suppress(Exception):
                    request(int(frame))
            except Exception:
                pass

    def _clear_prefetch(self) -> None:
        clear = getattr(self._provider, "clear_prefetch", None)
        if callable(clear):
            with contextlib.suppress(Exception):
                clear()

    def _reset_prefetch(self) -> None:
        self._clear_prefetch()
        self._last_prefetch_time = -1e9
        self._last_prefetch_frame = None

    def refresh_loop_cache(self) -> None:
        setter = getattr(self._provider, "set_loop_range", None)
        if not callable(setter):
            return
        if self._loop_mode == LoopMode.OFF:
            target = None
        elif self._loop_mode == LoopMode.ALL:
            target = self._video_range()
        else:
            target = self._loop_range_override or self._analysis_range()
        with contextlib.suppress(Exception):
            setter(target)

    def _prefetch_frames(self, target: int, frame_range: FrameRange | None) -> None:
        prefetch = getattr(self._provider, "prefetch", None)
        if not callable(prefetch):
            return
        now = self._now()
        should = (
            self._last_prefetch_time < 0
            or now - self._last_prefetch_time >= 0.1
            or self._last_prefetch_frame is None
            or abs(target - self._last_prefetch_frame) >= 8
        )
        if not should:
            return
        if frame_range is None:
            indices = [target + i for i in range(1, 13)]
        else:
            span = frame_range.count
            count = min(24, max(12, int(round(12 * max(1.0, self._speed)))))
            indices = []
            for i in range(1, count + 1):
                idx = target + i
                if self._loop_mode != LoopMode.OFF:
                    idx = frame_range.start + ((idx - frame_range.start) % span)
                if frame_range.start <= idx < frame_range.end:
                    indices.append(idx)
        if indices:
            with contextlib.suppress(Exception):
                prefetch(indices)
            self._last_prefetch_time = now
            self._last_prefetch_frame = target

    def _compute_target(
        self, elapsed_s: float, frame_range: FrameRange | None, tb: TimeBase | None, fps: float
    ) -> tuple[int, bool]:
        """Return (target_frame, should_stop_at_end)."""
        elapsed_s = max(0.0, float(elapsed_s))
        if tb is not None and tb.is_vfr and tb.index is not None:
            try:
                anchor_time = tb.time_of(self._anchor_frame)
            except ValueError:
                anchor_time = 0.0
            target_time = anchor_time + elapsed_s * self._speed
            start = frame_range.start if frame_range is not None else 0
            end = frame_range.end if frame_range is not None else tb.meta.frame_count or 0
            if end <= start:
                return self._anchor_frame, True
            if self._loop_mode != LoopMode.OFF and frame_range is not None:
                try:
                    first_time = tb.time_of(start)
                    last_time = tb.time_of(end - 1)
                except ValueError:
                    first_time, last_time = 0.0, 0.0
                span = last_time - first_time
                if span <= 0.0:
                    return start, False
                target_time = first_time + ((target_time - first_time) % span)
            # binary search last frame whose time <= target_time
            lo, hi = start, end - 1
            best = start
            while lo <= hi:
                mid = (lo + hi) // 2
                try:
                    mt = tb.time_of(mid)
                except ValueError:
                    mt = float("inf")
                if mt <= target_time + 1e-9:
                    best = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if self._loop_mode != LoopMode.OFF and frame_range is not None:
                return best, False
            if target_time >= _time_of_clamped(tb, end - 1) + 1e-9 and best >= end - 1:
                # determine if next frame time has passed
                return end - 1, True
            return best, False
        frames_float = elapsed_s * fps * self._speed
        advance = int(math.floor(frames_float + 1e-9))
        target = self._anchor_frame + advance
        if frame_range is None:
            return target, False
        if frame_range.start <= target < frame_range.end:
            return target, False
        if self._loop_mode != LoopMode.OFF:
            span = frame_range.count
            wrapped = frame_range.start + ((target - frame_range.start) % span)
            return wrapped, False
        return frame_range.end - 1, True

    # ----- public API ----------------------------------------------------
    def play(self) -> None:
        if self._playing:
            return
        if (
            self._loop_mode == LoopMode.SELECTED
            and self._loop_range_override is None
            and self._analysis_range() is None
        ):
            self._loop_mode = LoopMode.OFF
        frame_range = self._active_range()
        tb = self._current_timebase()
        fps = self._fps(tb)
        if frame_range is None or fps <= 0:
            return
        previous_frame = self._current_frame
        if (
            self._loop_mode == LoopMode.SELECTED
            and self._loop_range_override is None
            and not (frame_range.start <= previous_frame < frame_range.end)
        ):
            self._current_frame = frame_range.start
        self._current_frame = self._clamp_to_range(self._current_frame, frame_range)
        self._anchor_frame = self._current_frame
        self._anchor_time = self._now()
        self._last_requested = self._current_frame
        self._last_prefetch_time = -1e9
        self._last_prefetch_frame = None
        self._selected_loop_range = frame_range if self._loop_mode == LoopMode.SELECTED else None
        self.refresh_loop_cache()
        self._playing = True
        self._timer.start()
        if self._current_frame != previous_frame:
            self._request_provider_frame(self._current_frame)
            self.sig_frame_changed.emit(self._current_frame)
        self.sig_playing_changed.emit(True)

    def pause(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._timer.stop()
        self._clear_prefetch()
        self.sig_playing_changed.emit(False)

    def toggle(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    def sync_frame(self, frame: int) -> None:
        """Synchronize playback anchor with a frame changed outside playback."""
        try:
            target = int(frame)
        except (TypeError, ValueError):
            return
        frame_range = self._video_range()
        target = self._clamp_to_range(target, frame_range)
        self._current_frame = target
        self._anchor_frame = target
        self._anchor_time = self._now()
        self._last_requested = target
        self._last_prefetch_time = -1e9
        self._last_prefetch_frame = None

    def seek(self, frame: int) -> None:
        try:
            target = int(frame)
        except (TypeError, ValueError):
            return
        frame_range = self._video_range()
        target = self._clamp_to_range(target, frame_range)
        self._current_frame = target
        self._anchor_frame = target
        self._anchor_time = self._now()
        self._last_requested = target
        self._reset_prefetch()
        self._prefetch_frames(target, frame_range)
        self._request_provider_frame(target)
        self.sig_frame_changed.emit(target)

    def step(self, delta: int) -> None:
        if self._playing:
            self.pause()
        frame_range = self._video_range()
        target = self._current_frame + int(delta)
        target = self._clamp_to_range(target, frame_range)
        self.seek(target)

    def set_speed(self, speed: float) -> None:
        try:
            value = float(speed)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"播放速度必须为正数: {speed!r}") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"播放速度必须为正数: {speed!r}")
        if value == self._speed:
            return
        if self._playing:
            now = self._now()
            frame_range = self._active_range()
            self._current_frame = self._clamp_to_range(self._current_frame, frame_range)
            self._anchor_frame = self._current_frame
            self._anchor_time = now
        self._speed = value
        self._reset_prefetch()

    def set_loop_mode(self, mode: LoopMode | str) -> None:
        try:
            new_mode = LoopMode(mode) if not isinstance(mode, LoopMode) else mode
        except ValueError as exc:
            raise ValueError(f"无效循环模式: {mode!r}") from exc
        if new_mode == LoopMode.SELECTED and self._analysis_range() is None:
            new_mode = LoopMode.OFF
        self._loop_mode = new_mode
        if new_mode != LoopMode.SELECTED:
            self._loop_range_override = None
            self._selected_loop_range = None
        self._reset_prefetch()
        self.refresh_loop_cache()
        if self._playing:
            self._current_range_anchor()
        elif new_mode == LoopMode.SELECTED:
            self._selected_loop_range = self._loop_range_override or self._analysis_range()

    def set_loop(self, enabled: bool, range: FrameRange | None = None) -> None:
        if range is not None and not isinstance(range, FrameRange):
            raise ValueError("loop range 必须是 FrameRange 或 None")
        if not enabled:
            self._loop_range_override = None
            self.set_loop_mode(LoopMode.OFF)
            return
        if range is not None:
            base = self._video_range()
            loop_range = range.intersect(base) if base is not None else range
            if loop_range is None:
                raise ValueError("loop range 与视频帧范围没有交集")
            self._loop_range_override = loop_range
            self._loop_mode = LoopMode.SELECTED
        elif self._analysis_range() is not None:
            self._loop_range_override = None
            self._loop_mode = LoopMode.SELECTED
        else:
            self._loop_range_override = None
            self._loop_mode = LoopMode.ALL
        self._reset_prefetch()
        self.refresh_loop_cache()
        if self._playing:
            self._current_range_anchor()
        elif self._loop_mode == LoopMode.SELECTED:
            self._selected_loop_range = self._loop_range_override or self._analysis_range()
        else:
            self._selected_loop_range = None

    def sync_loop_range(self) -> None:
        """Re-anchor selected-loop playback when its frame range changes."""
        if self._loop_mode != LoopMode.SELECTED:
            self._selected_loop_range = None
            return
        frame_range = self._loop_range_override or self._analysis_range()
        if frame_range is None:
            self._selected_loop_range = None
            self.refresh_loop_cache()
            return
        if not self._playing:
            self._selected_loop_range = frame_range
            self._reset_prefetch()
            self.refresh_loop_cache()
            return
        if self._selected_loop_range == frame_range:
            return
        self._selected_loop_range = frame_range
        self._reset_prefetch()
        self.refresh_loop_cache()
        if frame_range.start <= self._current_frame < frame_range.end:
            self._anchor_frame = self._current_frame
            self._anchor_time = self._now()
            return
        target = frame_range.start
        self._current_frame = target
        self._anchor_frame = target
        self._anchor_time = self._now()
        self._last_requested = target
        self._request_provider_frame(target)
        self.sig_frame_changed.emit(target)

    def _current_range_anchor(self) -> None:
        frame_range = self._active_range()
        previous_frame = self._current_frame
        if (
            self._loop_mode == LoopMode.SELECTED
            and frame_range is not None
            and not (frame_range.start <= self._current_frame < frame_range.end)
        ):
            target = frame_range.start
        else:
            target = self._clamp_to_range(self._current_frame, frame_range)
        self._current_frame = target
        self._anchor_frame = target
        self._anchor_time = self._now()
        self._last_requested = target
        self._selected_loop_range = frame_range if self._loop_mode == LoopMode.SELECTED else None
        if self._current_frame != previous_frame:
            self._request_provider_frame(self._current_frame)
            self.sig_frame_changed.emit(self._current_frame)

    # ----- timer callback ------------------------------------------------
    def on_tick(self) -> None:
        if not self._playing:
            return
        if self._loop_mode == LoopMode.SELECTED:
            self.sync_loop_range()
        frame_range = self._active_range()
        tb = self._current_timebase()
        fps = self._fps(tb)
        if frame_range is None or fps <= 0:
            self.pause()
            return
        now = self._now()
        elapsed = now - self._anchor_time
        target, stop_at_end = self._compute_target(elapsed, frame_range, tb, fps)
        target = self._clamp_to_range(target, frame_range)
        self._current_frame = target
        if target != self._last_requested:
            self._last_requested = target
            self._request_provider_frame(target)
            self.sig_frame_changed.emit(target)
            self._prefetch_frames(target, frame_range)
        if stop_at_end:
            self.pause()

    def shutdown(self) -> None:
        was_playing = self._playing
        self._playing = False
        self._timer.stop()
        self._clear_prefetch()
        if was_playing:
            self.sig_playing_changed.emit(False)


def _time_of_clamped(tb: TimeBase, frame: int) -> float:
    try:
        return tb.time_of(frame)
    except ValueError:
        return float("inf")
