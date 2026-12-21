"""Time base helpers for constant and variable frame rate videos."""

from __future__ import annotations

from fractions import Fraction
from math import floor
from typing import TYPE_CHECKING

from qtracker.core.models import Calibration, VideoMeta

if TYPE_CHECKING:
    from qtracker.core.video.source import VideoIndex


class TimeBase:
    """Converts frame indices to timestamps and intervals.

    Priority:
      1. ``Calibration.fps_override`` (constant frame rate override)
      2. ``VideoIndex.frame_times_s`` when the video is variable frame rate
      3. ``VideoMeta.fps`` (constant frame rate)
    """

    def __init__(
        self,
        meta: VideoMeta,
        index: "VideoIndex | None" = None,
        fps_override: Fraction | None = None,
    ):
        self.meta = meta
        self.index = index
        if fps_override is not None:
            if fps_override <= 0:
                raise ValueError(f"fps_override 必须大于 0: {fps_override}")
            self._mode = "constant"
            self.fps = Fraction(fps_override)
            self._times = None
        elif index is not None and index.is_vfr and index.frame_times_s is not None:
            self._mode = "vfr"
            self.fps = meta.fps
            self._times = index.frame_times_s
        else:
            self._mode = "constant"
            self.fps = meta.fps
            self._times = None

    @classmethod
    def from_calibration(
        cls,
        meta: VideoMeta,
        calibration: Calibration,
        index: "VideoIndex | None" = None,
    ) -> "TimeBase":
        return cls(meta, index=index, fps_override=calibration.fps_override)

    @property
    def is_vfr(self) -> bool:
        return self._mode == "vfr"

    def time_of(self, frame: int) -> float:
        if frame < 0:
            raise ValueError(f"帧号不能为负: {frame}")
        if self._mode == "vfr":
            if frame >= len(self._times):
                raise ValueError(f"帧号超出范围: {frame} >= {len(self._times)}")
            return float(self._times[frame])
        return float(frame) / float(self.fps)

    def frame_interval(self, f_from: int, f_to: int) -> float:
        if f_to <= f_from:
            raise ValueError(f"帧间隔必须为正: from={f_from}, to={f_to}")
        return self.time_of(f_to) - self.time_of(f_from)

    @staticmethod
    def seconds_to_frames(seconds: float, fps: Fraction) -> int:
        if seconds < 0:
            raise ValueError(f"秒数不能为负: {seconds}")
        if fps <= 0:
            raise ValueError(f"fps 必须大于 0: {fps}")
        frames = float(seconds) * float(fps)
        nearest = round(frames)
        if abs(frames - nearest) <= 1e-9 * max(1.0, abs(frames)):
            return int(nearest)
        return int(floor(frames))
