"""Synthetic TrackSet generators for project/round-trip tests."""

from __future__ import annotations

import numpy as np

from qtracker.core.models import ObservationSource, Track, TrackSet


def random_track_set(
    seed: int = 0,
    n_tracks: int = 5,
    n_frames: int = 30,
    gap_ratio: float = 0.1,
) -> TrackSet:
    rng = np.random.default_rng(seed)
    tracks: list[Track] = []
    for track_index in range(n_tracks):
        n_obs = max(2, int(n_frames * (1.0 - gap_ratio)))
        n_obs = min(n_obs, n_frames)
        frames = np.sort(rng.choice(n_frames, size=n_obs, replace=False)).astype(np.int32)
        start_x = float(rng.uniform(5, 500))
        start_y = float(rng.uniform(5, 400))
        xs = (start_x + frames.astype(np.float64) * rng.uniform(-2, 2) + rng.normal(0, 0.2, len(frames))).astype(
            np.float32
        )
        ys = (start_y + frames.astype(np.float64) * rng.uniform(-2, 2) + rng.normal(0, 0.2, len(frames))).astype(
            np.float32
        )
        sources = rng.integers(
            int(ObservationSource.AUTO),
            int(ObservationSource.INTERPOLATED) + 1,
            size=len(frames),
            dtype=np.uint8,
        )
        tracks.append(Track(track_index + 1, frames, xs, ys, sources))
    return TrackSet.from_tracks(tracks, next_id=n_tracks + 1)
