"""Tests for tracking identity metrics."""

from __future__ import annotations

from qtracker.core.analysis.tracking_metrics import compute_tracking_metrics
from qtracker.core.models import Track, TrackSet


def _set(tracks):
    return TrackSet.from_tracks(tracks, next_id=len(tracks) + 1)


def test_tracking_metrics_perfect_and_errors():
    frames = list(range(5))
    gt = _set([Track(1, frames, [float(f) for f in frames], [0.0] * 5)])
    pred = _set([Track(1, frames, [float(f) for f in frames], [0.0] * 5)])
    m = compute_tracking_metrics(gt, pred)
    assert m.idf1 == 1.0 and m.mota == 1.0 and m.id_switches == 0
    assert m.tp == 5 and m.fp == 0 and m.fn == 0

    missing = _set([Track(1, [0, 1], [0.0, 1.0], [0.0, 0.0])])
    m2 = compute_tracking_metrics(gt, missing)
    assert m2.idf1 < 1.0 and m2.fn > 0 and m2.mota < 1.0

    extra = _set([Track(1, frames, [float(f) for f in frames], [0.0] * 5), Track(2, [0], [50.0], [0.0])])
    m3 = compute_tracking_metrics(gt, extra)
    assert m3.fp == 1 and m3.mota < 1.0


def test_tracking_id_switches():
    gt = _set(
        [
            Track(1, [0, 1, 2], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]),
            Track(2, [0, 1, 2], [50.0, 50.0, 50.0], [0.0, 0.0, 0.0]),
        ]
    )
    pred = _set(
        [
            Track(1, [0, 1], [0.0, 0.0], [0.0, 0.0]),
            Track(2, [0, 1], [50.0, 50.0], [0.0, 0.0]),
            Track(3, [2], [0.0], [0.0]),
            Track(4, [2], [50.0], [0.0]),
        ]
    )
    m = compute_tracking_metrics(gt, pred)
    assert m.id_switches == 2 and m.idf1 < 1.0
