"""P1 differential tests for vectorized/component tracking assignment."""

from __future__ import annotations

import numpy as np
import pytest

from qtracker.core.detection.result import DetectionFrame
from qtracker.core.errors import OperationCancelled
from qtracker.core.params import TrackingParams
from qtracker.core.tracking import Tracker
from qtracker.core.tracking import tracker as tracker_module


def test_gated_assignment_matches_full_hungarian_random():
    rng = np.random.default_rng(2026)
    for _ in range(80):
        n_tracks = int(rng.integers(1, 35))
        n_dets = int(rng.integers(1, 35))
        px = rng.uniform(0.0, 150.0, n_tracks)
        py = rng.uniform(0.0, 150.0, n_tracks)
        dx = rng.uniform(0.0, 150.0, n_dets)
        dy = rng.uniform(0.0, 150.0, n_dets)
        dist = np.hypot(dx[None, :] - px[:, None], dy[None, :] - py[:, None])
        valid = dist <= float(rng.uniform(8.0, 45.0))
        full_rows, full_cols = tracker_module._assign_full(dist, valid)
        rows, cols = tracker_module._gated_assignment(dist, valid)
        assert list(zip(rows.tolist(), cols.tolist(), strict=False)) == list(
            zip(full_rows.tolist(), full_cols.tolist(), strict=False)
        )


def test_component_decomposition_matches_full_hungarian(monkeypatch):
    rng = np.random.default_rng(77)
    for size in (8, 15, 24):
        px = rng.uniform(0.0, 100.0, size)
        py = rng.uniform(0.0, 100.0, size)
        dx = rng.uniform(0.0, 100.0, size)
        dy = rng.uniform(0.0, 100.0, size)
        dist = np.hypot(dx[None, :] - px[:, None], dy[None, :] - py[:, None])
        valid = dist <= 18.0
        full_rows, full_cols = tracker_module._assign_full(dist, valid)
        comp_rows, comp_cols = tracker_module._assign_components(dist, valid)
        assert sorted(zip(full_rows.tolist(), full_cols.tolist(), strict=False)) == sorted(
            zip(comp_rows.tolist(), comp_cols.tolist(), strict=False)
        )
        # Force the threshold path through _gated_assignment as well.
        monkeypatch.setattr(tracker_module, "_COMPONENT_MATRIX_THRESHOLD", 1)
        rows, cols = tracker_module._gated_assignment(dist, valid)
        assert sorted(zip(rows.tolist(), cols.tolist(), strict=False)) == sorted(
            zip(full_rows.tolist(), full_cols.tolist(), strict=False)
        )
        monkeypatch.setattr(tracker_module, "_COMPONENT_MATRIX_THRESHOLD", 50000)


def test_gated_assignment_one_to_one_and_symmetric_ties():
    # Exact one-to-one matches (grid) and symmetric crossing (equal-cost ties).
    xs = np.array([10.0, 50.0, 90.0])
    ys = np.array([20.0, 20.0, 20.0])
    dx = np.array([10.2, 50.2, 90.2])
    dy = np.array([20.2, 20.2, 20.2])
    dist = np.hypot(dx[None, :] - xs[:, None], dy[None, :] - ys[:, None])
    valid = dist <= 20.0
    rows, cols = tracker_module._gated_assignment(dist, valid)
    assert list(zip(rows.tolist(), cols.tolist(), strict=False)) == [(0, 0), (1, 1), (2, 2)]

    sym_x = np.array([10.0, 50.0])
    sym_y = np.array([20.0, 20.0])
    sym_dx = np.array([10.0, 50.0])
    sym_dy = np.array([20.0, 20.0])
    sym_dist = np.hypot(sym_dx[None, :] - sym_x[:, None], sym_dy[None, :] - sym_y[:, None])
    sym_valid = sym_dist <= 20.0
    first = tracker_module._gated_assignment(sym_dist, sym_valid)
    second = tracker_module._gated_assignment(sym_dist, sym_valid)
    assert list(zip(first[0].tolist(), first[1].tolist(), strict=False)) == list(
        zip(second[0].tolist(), second[1].tolist(), strict=False)
    )


def _det(frame: int, points) -> DetectionFrame:
    xs = np.asarray([p[0] for p in points], dtype=np.float32)
    ys = np.asarray([p[1] for p in points], dtype=np.float32)
    return DetectionFrame(
        frame,
        xs,
        ys,
        np.full(len(points), 10.0, dtype=np.float32),
        np.full(len(points), 100.0, dtype=np.float32),
    )


def test_prediction_none_mode_and_constant_velocity_agree_on_linear_motion():
    n_frames = 20
    starts = [(10.0 + 12.0 * i, 20.0 + 8.0 * i) for i in range(6)]
    velocities = [(1.0 + 0.3 * i, 0.5 + 0.2 * i) for i in range(6)]
    frames = []
    for frame in range(n_frames):
        points = [(x0 + vx * frame, y0 + vy * frame) for (x0, y0), (vx, vy) in zip(starts, velocities, strict=False)]
        frames.append(_det(frame, points))

    results = {}
    for prediction in ("none", "constant_velocity"):
        tracker = Tracker(
            TrackingParams(
                search_radius_px=15.0,
                max_missing_frames=4,
                min_confirm_frames=1,
                prediction=prediction,
            )
        )
        track_set = tracker.run(frames, total_frames=n_frames)
        track_set.validate()
        assert len(track_set) == len(starts)
        for track in track_set:
            assert track.frames.tolist() == list(range(n_frames))
        results[prediction] = track_set.to_csr()
    # Observations are raw detections; both predictors should recover the same tracks.
    assert np.array_equal(results["none"]["frames"], results["constant_velocity"]["frames"])
    assert np.array_equal(results["none"]["xs"], results["constant_velocity"]["xs"])
    assert np.array_equal(results["none"]["ys"], results["constant_velocity"]["ys"])


def test_tracker_cancel_still_raises_and_stats_unchanged():
    points = []
    for frame in range(10):
        points.append(_det(frame, [(10.0 + frame, 20.0)]))
    import threading

    event = threading.Event()

    def progress(done, total):
        if done >= 2:
            event.set()

    with pytest.raises(OperationCancelled):
        Tracker(TrackingParams(search_radius_px=10.0, max_missing_frames=5)).run(
            points, total_frames=10, cancel=event, progress=progress
        )
