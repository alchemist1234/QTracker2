from fractions import Fraction

import numpy as np
import pytest

from qtracker.core.models import Calibration, VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.core.video.source import VideoIndex


def test_constant_fps_timebase_2997():
    meta = VideoMeta(width=10, height=10, fps=Fraction(30000, 1001), frame_count=30000)
    tb = TimeBase(meta)
    assert tb.fps == Fraction(30000, 1001)
    assert tb.is_vfr is False
    assert tb.time_of(0) == 0.0
    assert tb.time_of(30000) == pytest.approx(1001.0, abs=1e-9)
    assert tb.frame_interval(0, 30000) == pytest.approx(1001.0, abs=1e-9)
    assert tb.frame_interval(10, 11) == pytest.approx(1001 / 30000, abs=1e-12)
    assert TimeBase.seconds_to_frames(1001.0, Fraction(30000, 1001)) == 30000
    with pytest.raises(ValueError):
        tb.frame_interval(5, 5)
    with pytest.raises(ValueError):
        tb.frame_interval(6, 5)
    with pytest.raises(ValueError):
        tb.time_of(-1)
    with pytest.raises(ValueError):
        TimeBase.seconds_to_frames(-1, Fraction(10, 1))
    with pytest.raises(ValueError):
        TimeBase.seconds_to_frames(1, Fraction(0, 1))


def test_vfr_timebase_uses_pts_times():
    meta = VideoMeta(width=10, height=10, fps=Fraction(10, 1), frame_count=4)
    times = np.array([0.0, 0.05, 0.15, 0.35], dtype=np.float64)
    index = VideoIndex(
        frame_count=4,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=times,
        time_base=Fraction(1, 1000),
        is_vfr=True,
    )
    tb = TimeBase(meta, index=index)
    assert tb.is_vfr is True
    assert tb.fps == Fraction(10, 1)
    assert tb.time_of(2) == pytest.approx(0.15)
    assert tb.frame_interval(1, 3) == pytest.approx(0.30)
    with pytest.raises(ValueError):
        tb.time_of(4)


def test_fps_override_takes_priority_over_vfr():
    meta = VideoMeta(width=10, height=10, fps=Fraction(10, 1), frame_count=4)
    index = VideoIndex(
        frame_count=4,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=np.array([0.0, 0.05, 0.15, 0.35]),
        time_base=Fraction(1, 1000),
        is_vfr=True,
    )
    tb = TimeBase.from_calibration(meta, Calibration(fps_override=Fraction(20, 1)), index=index)
    assert tb.is_vfr is False
    assert tb.time_of(4) == pytest.approx(0.2)
    assert tb.frame_interval(0, 2) == pytest.approx(0.1)


def test_non_vfr_index_ignores_frame_times():
    meta = VideoMeta(width=10, height=10, fps=Fraction(25, 1), frame_count=3)
    index = VideoIndex(
        frame_count=3,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=np.array([9.0, 9.0, 9.0]),
        time_base=Fraction(1, 1000),
        is_vfr=False,
    )
    tb = TimeBase(meta, index=index)
    assert tb.is_vfr is False
    assert tb.time_of(2) == pytest.approx(2 / 25)
