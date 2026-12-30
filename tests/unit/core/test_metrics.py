from fractions import Fraction

import numpy as np
import pytest

from qtracker.core.analysis import compute_metrics
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import Calibration, Track, TrackSet, VideoMeta
from qtracker.core.timebase import TimeBase
from qtracker.core.util import angle_to_y, distance
from qtracker.core.video.source import VideoIndex


def _timebase(fps=10):
    meta = VideoMeta(width=100, height=100, fps=Fraction(fps, 1), frame_count=1000)
    return TimeBase(meta)


def _metric_trackset():
    # Square path exercising all four angle quadrants
    track = Track(
        1,
        [0, 1, 2, 3, 4],
        [0.0, 0.0, 1.0, 1.0, 0.0],
        [0.0, 1.0, 1.0, 0.0, 0.0],
    )
    return TrackSet.from_tracks([track], next_id=2)


def test_metrics_angles_units_and_summaries():
    result = compute_metrics(_metric_trackset(), _timebase(10), Calibration(px_per_um=1.0))
    assert result.units.space == "um"
    assert result.units.speed == "um/s"
    assert result.px_per_um == 1.0
    assert result.fps == Fraction(10, 1)
    assert result.obs_track_id.tolist() == [1, 1, 1, 1, 1]
    assert result.obs_frame.tolist() == [0, 1, 2, 3, 4]
    assert np.isnan(result.obs_dx[0]) and np.isnan(result.obs_dy[0])
    assert np.isnan(result.obs_distance[0])
    assert np.isnan(result.obs_dt_s[0]) and np.isnan(result.obs_speed[0]) and np.isnan(result.obs_angle_deg[0])
    assert np.allclose(result.obs_distance[1:], 1.0)
    assert np.allclose(result.obs_dt_s[1:], 0.1)
    assert np.allclose(result.obs_speed[1:], 10.0)
    assert np.allclose(result.obs_angle_deg[1:], [0.0, 90.0, 180.0, 270.0])
    assert np.allclose(result.obs_time_s, [0.0, 0.1, 0.2, 0.3, 0.4])
    summary = result.summaries[1]
    assert summary.track_id == 1
    assert summary.n_obs == 5
    assert summary.first_frame == 0 and summary.last_frame == 4
    assert summary.duration_s == pytest.approx(0.4)
    assert summary.path_length == pytest.approx(4.0)
    assert summary.net_displacement == pytest.approx(0.0)
    assert summary.mean_speed == pytest.approx(10.0)
    assert summary.median_speed == pytest.approx(10.0)
    assert summary.max_speed == pytest.approx(10.0)


def test_metrics_gap_and_calibration_scaling():
    track = Track(1, [0, 1, 4], [0.0, 0.0, 0.0], [0.0, 4.0, 4.0])
    ts = TrackSet.from_tracks([track], next_id=2)
    result = compute_metrics(ts, _timebase(10), Calibration(px_per_um=2.0))
    # px: 0 -> 4 px (2 um) in 0.1s; then no movement over 0.3s
    assert result.units.space == "um"
    assert result.obs_x_px.tolist() == pytest.approx([0.0, 0.0, 0.0])
    assert result.obs_y_px.tolist() == pytest.approx([0.0, 4.0, 4.0])
    assert result.obs_y.tolist() == pytest.approx([0.0, 2.0, 2.0])
    assert result.obs_distance[1] == pytest.approx(2.0)
    assert result.obs_dt_s[1] == pytest.approx(0.1)
    assert result.obs_speed[1] == pytest.approx(20.0)
    assert result.obs_dt_s[2] == pytest.approx(0.3)
    assert result.obs_speed[2] == pytest.approx(0.0)
    assert result.obs_angle_deg[2] == pytest.approx(0.0)
    summary = result.summaries[1]
    assert summary.path_length == pytest.approx(2.0)
    assert summary.net_displacement == pytest.approx(2.0)
    assert summary.mean_speed == pytest.approx(10.0)
    assert summary.duration_s == pytest.approx(0.4)


def test_metrics_uncalibrated_uses_pixel_units():
    result = compute_metrics(_metric_trackset(), _timebase(10), Calibration())
    assert result.units.space == "px"
    assert result.units.speed == "px/s"
    assert result.units.distance == "px"
    assert result.px_per_um is None
    assert result.obs_x.tolist() == pytest.approx(result.obs_x_px.tolist())
    assert result.obs_speed[1] == pytest.approx(10.0)


def test_metrics_single_observation_and_empty():
    one = TrackSet.from_tracks([Track(2, [5], [3.0], [4.0])], next_id=3)
    result = compute_metrics(one, _timebase(10), Calibration())
    assert result.obs_track_id.tolist() == [2]
    assert np.isnan(result.obs_speed[0])
    summary = result.summaries[2]
    assert summary.n_obs == 1
    assert summary.path_length == 0.0
    assert summary.net_displacement == 0.0
    assert np.isnan(summary.mean_speed)
    assert np.isnan(summary.median_speed)
    assert np.isnan(summary.max_speed)
    assert summary.duration_s == 0.0

    empty = compute_metrics(TrackSet(), _timebase(10), Calibration())
    assert len(empty.obs_track_id) == 0
    assert empty.summaries == {}
    assert empty.obs_speed.dtype == np.float64


def test_metrics_2997_fps_precision():
    meta = VideoMeta(width=100, height=100, fps=Fraction(30000, 1001), frame_count=100)
    tb = TimeBase(meta)
    ts = TrackSet.from_tracks([Track(1, [0, 1], [0.0, 0.0], [0.0, 1.0])], next_id=2)
    result = compute_metrics(ts, tb, Calibration(px_per_um=1.0))
    assert result.obs_time_s[1] == pytest.approx(1001 / 30000, abs=1e-12)
    assert result.obs_speed[1] == pytest.approx(1.0 / (1001 / 30000), abs=1e-6)


def test_metrics_vfr_timebase_and_non_monotonic_times():
    meta = VideoMeta(width=100, height=100, fps=Fraction(10, 1), frame_count=3)
    index = VideoIndex(
        frame_count=3,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=np.array([0.0, 0.05, 0.15]),
        time_base=Fraction(1, 1000),
        is_vfr=True,
    )
    tb = TimeBase(meta, index=index)
    ts = TrackSet.from_tracks([Track(1, [0, 1, 2], [0.0, 1.0, 2.0], [0.0, 0.0, 0.0])], next_id=2)
    result = compute_metrics(ts, tb, Calibration(px_per_um=1.0))
    assert result.obs_dt_s[1] == pytest.approx(0.05)
    assert result.obs_dt_s[2] == pytest.approx(0.1)
    assert result.obs_speed.tolist()[1:] == pytest.approx([20.0, 10.0])

    bad_index = VideoIndex(
        frame_count=3,
        keyframes=np.array([0], dtype=np.int32),
        frame_times_s=np.array([0.0, 0.2, 0.1]),
        time_base=Fraction(1, 1000),
        is_vfr=True,
    )
    bad_tb = TimeBase(meta, index=bad_index)
    with pytest.raises(CoreValidationError):
        compute_metrics(ts, bad_tb, Calibration())


def _reference_metrics(track_set, timebase, calibration):
    rows = {
        key: []
        for key in [
            "track_id",
            "frame",
            "time_s",
            "x_px",
            "y_px",
            "x",
            "y",
            "dx",
            "dy",
            "distance",
            "dt_s",
            "speed",
            "angle_deg",
        ]
    }
    scale = 1.0 / calibration.px_per_um if calibration.px_per_um is not None else 1.0
    for track in track_set:
        prev = None
        for frame, x_px, y_px in zip(track.frames, track.xs, track.ys, strict=False):
            x = float(x_px) * scale
            y = float(y_px) * scale
            time_s = timebase.time_of(int(frame))
            row = {
                "track_id": track.id,
                "frame": int(frame),
                "time_s": time_s,
                "x_px": float(x_px),
                "y_px": float(y_px),
                "x": x,
                "y": y,
                "dx": float("nan"),
                "dy": float("nan"),
                "distance": float("nan"),
                "dt_s": float("nan"),
                "speed": float("nan"),
                "angle_deg": float("nan"),
            }
            if prev is not None:
                dt = time_s - prev["time_s"]
                dx = x - prev["x"]
                dy = y - prev["y"]
                dist = distance(0.0, 0.0, dx, dy)
                row.update(
                    dt_s=dt,
                    dx=dx,
                    dy=dy,
                    distance=dist,
                    speed=dist / dt,
                    angle_deg=angle_to_y(prev["x"], prev["y"], x, y),
                )
            rows_add(row, rows)
            prev = row
    return rows


def rows_add(row, rows):
    for key, value in row.items():
        rows[key].append(value)


def test_metrics_vectorized_matches_python_reference():
    rng = np.random.default_rng(7)
    tracks = []
    for track_id in range(1, 6):
        frames = np.sort(rng.choice(30, size=12, replace=False)).astype(np.int32)
        xs = rng.uniform(-50, 150, size=12).astype(np.float32)
        ys = rng.uniform(-50, 150, size=12).astype(np.float32)
        tracks.append(Track(track_id, frames, xs, ys))
    ts = TrackSet.from_tracks(tracks, next_id=6)
    tb = _timebase(10)
    calibration = Calibration(px_per_um=1.25)
    result = compute_metrics(ts, tb, calibration)
    reference = _reference_metrics(ts, tb, calibration)
    for key in [
        "track_id",
        "frame",
        "time_s",
        "x_px",
        "y_px",
        "x",
        "y",
        "dx",
        "dy",
        "distance",
        "dt_s",
        "speed",
        "angle_deg",
    ]:
        actual = getattr(result, f"obs_{key}")
        expected = np.asarray(reference[key])
        if actual.dtype.kind == "f":
            assert np.allclose(actual, expected, equal_nan=True, atol=1e-4), key
        else:
            assert np.array_equal(actual, expected.astype(actual.dtype)), key


def test_metrics_input_validation():
    with pytest.raises(CoreValidationError):
        compute_metrics("bad", _timebase(), Calibration())  # type: ignore[arg-type]
    with pytest.raises(CoreValidationError):
        compute_metrics(TrackSet(), "bad", Calibration())  # type: ignore[arg-type]
    with pytest.raises(CoreValidationError):
        compute_metrics(TrackSet(), _timebase(), "bad")  # type: ignore[arg-type]
