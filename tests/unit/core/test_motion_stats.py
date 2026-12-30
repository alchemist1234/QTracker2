"""Tests for scientific motion statistics and drift correction."""

from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest

from qtracker.core.analysis.motion_stats import (
    MotionAnalysisOptions,
    apply_drift_correction,
    compute_motion_stats,
    estimate_drift,
    motion_stats_to_dict,
)
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import Calibration, Track, TrackSet, VideoMeta
from qtracker.core.timebase import TimeBase


def _timebase(fps: int = 10) -> TimeBase:
    meta = VideoMeta(width=200, height=200, fps=Fraction(fps, 1), frame_count=500)
    return TimeBase(meta)


def _set(tracks: list[Track]) -> TrackSet:
    return TrackSet.from_tracks(tracks, next_id=len(tracks) + 1)


def test_msd_and_diffusion_for_linear_and_brownian_motion():
    frames = np.arange(0, 21)
    linear = Track(1, frames, frames.astype(float) * 2.0, np.zeros(21))
    rng = np.random.default_rng(7)
    steps = rng.normal(0.0, 1.0, size=(20, 2))
    positions = np.vstack([np.zeros((1, 2)), np.cumsum(steps, axis=0)])
    brownian = Track(2, frames, positions[:, 0], positions[:, 1])
    result = compute_motion_stats(_set([linear, brownian]), _timebase(10), Calibration())
    assert 1 in result.msd and 2 in result.msd
    assert result.msd[1].lag_frames.tolist()[:3] == [1, 2, 3]
    # Linear motion MSD = (v * dt)^2, D fit is linear in dt
    assert result.diffusion[1].diffusion_coefficient is not None
    assert result.diffusion[1].anomalous_exponent == pytest.approx(2.0, abs=1e-6)
    assert result.msd_global is not None and len(result.msd_global.msd) >= 1
    payload = motion_stats_to_dict(result)
    assert "msd" in payload and "diffusion" in payload


def test_drift_correction_and_smoothing():
    frames = np.arange(0, 11)
    drift_per_frame = 0.5
    xs = 10.0 + frames * drift_per_frame
    ys = np.full(11, 20.0)
    track = Track(1, frames, xs, ys)
    ts = _set([track])
    drift = estimate_drift(ts)
    assert drift.drift_x[1] == pytest.approx(drift_per_frame)
    assert drift.drift_x[-1] == pytest.approx(drift_per_frame * 10)
    corrected = apply_drift_correction(ts, drift)
    assert np.allclose(corrected.get(1).xs, 10.0, atol=0.2)
    result = compute_motion_stats(
        ts,
        _timebase(10),
        Calibration(px_per_um=1.0),
        MotionAnalysisOptions(drift_correction=True, speed_smoothing="local_poly", smoothing_window=5),
    )
    assert result.corrected_tracks is not None
    assert result.drift is not None
    assert 1 in result.smoothed_speed
    assert result.angle_histogram is not None
    assert result.vector_field is not None
    assert result.density_heatmap is not None


def test_motion_options_validation_and_empty_trackset():
    with pytest.raises(CoreValidationError):
        MotionAnalysisOptions(speed_smoothing="bad")
    with pytest.raises(CoreValidationError):
        MotionAnalysisOptions(smoothing_window=3, smoothing_polyorder=3)
    empty = TrackSet()
    result = compute_motion_stats(empty, _timebase(), Calibration())
    assert result.msd_global is None
    assert result.vector_field is None
    assert result.angle_histogram is not None
