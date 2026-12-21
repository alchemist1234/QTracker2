import threading

import numpy as np
import pytest

from qtracker.core.detection.result import DetectionFrame
from qtracker.core.errors import CoreValidationError, OperationCancelled
from qtracker.core.params import TrackingParams
from qtracker.core.tracking import Kalman2D, Tracker
from qtracker.core.tracking.edits import set_observation


def det(frame: int, points) -> DetectionFrame:
    points = list(points)
    xs = np.asarray([p[0] for p in points], dtype=np.float32)
    ys = np.asarray([p[1] for p in points], dtype=np.float32)
    areas = np.full(len(points), 10.0, dtype=np.float32)
    intensities = np.full(len(points), 100.0, dtype=np.float32)
    return DetectionFrame(frame, xs, ys, areas, intensities)


def _default_params(**kwargs) -> TrackingParams:
    defaults = dict(search_radius_px=20.0, max_missing_frames=10, min_confirm_frames=1)
    defaults.update(kwargs)
    return TrackingParams(**defaults)


def test_kalman_constant_velocity_prediction_and_covariance():
    kalman = Kalman2D(process_noise=0.1, measurement_noise=0.5)
    assert kalman.predict(1) == (0.0, 0.0)
    kalman.initialize(0.0, 0.0)
    for t in range(1, 12):
        if t > 1:
            kalman.predict(1)
        kalman.update(2.0 * t, 3.0 * t)
    px, py = kalman.predict(1)
    assert px == pytest.approx(2.0 * 12, abs=0.8)
    assert py == pytest.approx(3.0 * 12, abs=0.8)
    vx, vy = kalman.velocity
    assert vx == pytest.approx(2.0, abs=0.2)
    assert vy == pytest.approx(3.0, abs=0.2)
    assert np.allclose(kalman.cov, kalman.cov.T)
    assert np.linalg.eigvalsh(kalman.cov).min() >= -1e-9
    with pytest.raises(ValueError):
        kalman.predict(0)
    with pytest.raises(ValueError):
        Kalman2D(process_noise=-1)
    with pytest.raises(ValueError):
        Kalman2D(measurement_noise=0)


def test_linear_tracks_with_noise_associate_correctly():
    rng = np.random.default_rng(1)
    n_frames = 20
    starts = [(10.0 + 15 * i, 20.0 + 5 * i) for i in range(5)]
    velocities = [(1.5, 0.5), (-1.0, 1.2), (0.8, -0.7), (0.0, 1.8), (2.0, 0.0)]
    frames = []
    truth_positions = []
    for frame in range(n_frames):
        points = []
        truth = []
        for (x0, y0), (vx, vy) in zip(starts, velocities):
            x = x0 + vx * frame + rng.normal(0, 0.3)
            y = y0 + vy * frame + rng.normal(0, 0.3)
            points.append((x, y))
            truth.append((x, y))
        frames.append(det(frame, points))
        truth_positions.append(truth)

    tracker = Tracker(_default_params(search_radius_px=15, max_missing_frames=5))
    result = tracker.run(frames)
    assert len(result) == 5
    assert tracker.stats.confirmed == 5
    # each track should own one detection per frame and follow a single ground-truth particle
    first_frame = result.frame_tracks(0)
    assert len(first_frame) == 5
    for track in result:
        assert len(track.frames) == n_frames
        # find closest ground-truth particle at frame 0
        start = (track.xs[0], track.ys[0])
        gt_index = int(
            np.argmin([np.hypot(start[0] - p[0], start[1] - p[1]) for p in truth_positions[0]])
        )
        x0, y0 = starts[gt_index]
        vx, vy = velocities[gt_index]
        expected_x = x0 + vx * np.asarray(track.frames)
        expected_y = y0 + vy * np.asarray(track.frames)
        assert np.all(np.abs(track.xs - expected_x) < 2.0)
        assert np.all(np.abs(track.ys - expected_y) < 2.0)


def test_crossing_tracks_keep_identity_with_constant_velocity():
    n_frames = 21
    frames = []
    for frame in range(n_frames):
        ax = 10.0 + 3.0 * frame
        bx = 70.0 - 3.0 * frame
        frames.append(det(frame, [(ax, 30.0), (bx, 30.0)]))
    tracker = Tracker(_default_params(search_radius_px=20, max_missing_frames=5))
    result = tracker.run(frames)
    assert len(result) == 2
    tracks = sorted(result, key=lambda t: t.xs[0])
    assert np.allclose(tracks[0].xs, 10.0 + 3.0 * np.arange(n_frames))
    assert np.allclose(tracks[0].ys, 30.0)
    assert np.allclose(tracks[1].xs, 70.0 - 3.0 * np.arange(n_frames))
    assert np.allclose(tracks[1].ys, 30.0)
    assert len(tracks[0]) == n_frames and len(tracks[1]) == n_frames


def test_near_miss_tracks_do_not_swap():
    # Two trajectories pass 4px apart at frame 5 while inside search radius
    frames = []
    for frame in range(11):
        ax = 10.0 + 4.0 * frame
        ay = 20.0
        bx = 10.0 + 4.0 * frame
        by = 24.0
        frames.append(det(frame, [(ax, ay), (bx, by)]))
    tracker = Tracker(_default_params(search_radius_px=20, max_missing_frames=5))
    result = tracker.run(frames)
    assert len(result) == 2
    tracks = sorted(result, key=lambda t: t.ys[0])
    assert np.allclose(tracks[0].ys, 20.0)
    assert np.allclose(tracks[1].ys, 24.0)
    assert np.allclose(tracks[0].xs, 10.0 + 4.0 * np.arange(11))


def test_gap_reconnection_and_max_missing_frames():
    points = [(10.0 + frame, 20.0) for frame in list(range(0, 5)) + list(range(10, 15))]
    frames = [det(frame, [point]) for frame, point in zip(list(range(0, 5)) + list(range(10, 15)), points)]

    tracker_reconnect = Tracker(_default_params(search_radius_px=10, max_missing_frames=6))
    reconnected = tracker_reconnect.run(frames)
    assert len(reconnected) == 1
    assert len(reconnected.ids()) == 1
    assert len(reconnected.get(1)) == 10
    assert list(reconnected.get(1).frames) == list(range(0, 5)) + list(range(10, 15))

    tracker_new = Tracker(_default_params(search_radius_px=10, max_missing_frames=5))
    split = tracker_new.run(frames)
    assert len(split) == 2


def test_min_confirm_frames_filters_transient_noise():
    frames = [
        det(0, [(100.0, 100.0)]),  # 1-frame transient noise
        det(1, [(20.0, 20.0)]),  # real track starts
        det(2, [(21.0, 20.0), (200.0, 200.0)]),  # 1-frame noise at far point
        det(3, [(22.0, 20.0), (201.0, 200.0)]),  # 2-frame transient noise
        det(4, [(23.0, 20.0)]),
        det(5, [(24.0, 20.0)]),
    ]
    tracker = Tracker(
        _default_params(search_radius_px=10, max_missing_frames=5, min_confirm_frames=3)
    )
    result = tracker.run(frames)
    assert len(result) == 1
    track = result.get(result.ids()[0])
    # Confirmed track includes tentative observations from its first hit
    assert list(track.frames) == [1, 2, 3, 4, 5]
    assert result.next_id == 2
    assert tracker.stats.deleted_tentative >= 2


def test_edge_cases_determinism_and_cancel():
    tracker = Tracker(_default_params())
    empty = tracker.run([])
    assert len(empty) == 0

    single = Tracker(_default_params()).run([det(0, [(5.5, 6.5)])])
    assert len(single) == 1
    assert single.get(1).frames.tolist() == [0]
    assert single.get(1).xs.tolist() == pytest.approx([5.5])
    assert single.get(1).sources.tolist() == [0]

    two_points = Tracker(_default_params()).run([det(0, [(1.0, 2.0), (3.0, 4.0)])])
    assert len(two_points) == 2
    assert all(len(track) == 1 for track in two_points)

    # Duplicate frame numbers rejected
    with pytest.raises(CoreValidationError):
        Tracker(_default_params()).run([det(0, [(1.0, 1.0)]), det(0, [(2.0, 2.0)])])
    # Negative frame rejected
    with pytest.raises(CoreValidationError):
        Tracker(_default_params()).run([det(-1, [])])
    with pytest.raises(CoreValidationError):
        Tracker(_default_params(appearance_weight=1.0))
    with pytest.raises(CoreValidationError):
        Tracker(_default_params(adaptive_gate=True))

    frames = [det(frame, [(10.0 + frame, 20.0)]) for frame in range(10)]
    first = Tracker(_default_params()).run(frames)
    second = Tracker(_default_params()).run(frames)
    for key in first.to_csr():
        assert np.array_equal(first.to_csr()[key], second.to_csr()[key])

    # Cancel mid-run via progress callback
    event = threading.Event()
    calls = []

    def progress(done, total):
        calls.append((done, total))
        if done >= 1:
            event.set()

    with pytest.raises(OperationCancelled):
        Tracker(_default_params()).run(frames, total_frames=10, cancel=event, progress=progress)
    assert calls and calls[0][0] == 1


def test_unsorted_input_is_sorted_and_tracks_start_at_one():
    frames = [det(2, [(20.0, 20.0)]), det(0, [(10.0, 20.0)]), det(1, [(15.0, 20.0)])]
    result = Tracker(_default_params(search_radius_px=10)).run(frames)
    assert result.ids() == [1]
    assert result.get(1).frames.tolist() == [0, 1, 2]
