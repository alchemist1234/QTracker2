"""Multi-object tracker using Kalman prediction and Hungarian assignment."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Iterable

import numpy as np
from scipy.optimize import linear_sum_assignment

from qtracker.core.detection.result import DetectionFrame
from qtracker.core.errors import CoreValidationError, OperationCancelled
from qtracker.core.models import ObservationSource, Track, TrackSet
from qtracker.core.params import TrackingParams
from qtracker.core.tracking.kalman import Kalman2D

logger = logging.getLogger(__name__)

_LARGE_COST = 1e9


@dataclass
class TrackStats:
    confirmed: int = 0
    tentative: int = 0
    deleted_tentative: int = 0
    id_switches: int = 0  # diagnostic placeholder; computed by test harness


@dataclass(eq=False)
class _TrackState:
    observations: list[tuple[int, float, float]] = field(default_factory=list)
    last_obs_frame: int = -1
    state_frame: int = -1
    hits: int = 0
    track_id: int | None = None
    kalman: Kalman2D | None = None
    predicted_x: float = 0.0
    predicted_y: float = 0.0

    @property
    def last_x(self) -> float:
        return self.observations[-1][1]

    @property
    def last_y(self) -> float:
        return self.observations[-1][2]

    def initialize_filter(self, process_noise: float, measurement_noise: float, prediction: str):
        if prediction == "constant_velocity":
            kalman = Kalman2D(process_noise, measurement_noise)
            kalman.initialize(self.last_x, self.last_y)
            self.kalman = kalman
        self.predicted_x = self.last_x
        self.predicted_y = self.last_y
        self.state_frame = self.last_obs_frame


class Tracker:
    """Detections -> trajectories using global assignment and track lifecycle."""

    def __init__(self, params: TrackingParams):
        if not isinstance(params, TrackingParams):
            raise CoreValidationError("Tracker 需要 TrackingParams")
        if params.appearance_weight != 0:
            raise CoreValidationError("v3.2 暂未实现 appearance_weight（请设为 0）")
        if params.adaptive_gate:
            raise CoreValidationError("v3.2 暂未实现 adaptive_gate（请设为 False）")
        self.params = params.model_copy(deep=True)
        self.stats = TrackStats()

    def _confirm(self, state: _TrackState, confirmed: list[_TrackState]) -> None:
        state.track_id = self._next_track_id
        self._next_track_id += 1
        confirmed.append(state)

    def run(
        self,
        frames: Iterable[DetectionFrame],
        *,
        total_frames: int | None = None,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> TrackSet:
        params = self.params
        frame_list = list(frames)
        for det in frame_list:
            if not isinstance(det, DetectionFrame):
                raise CoreValidationError("Tracker.run 仅接受 DetectionFrame 序列")
            if det.frame < 0:
                raise CoreValidationError(f"检测帧号不能为负: {det.frame}")
        frame_list.sort(key=lambda item: item.frame)
        for previous, current in zip(frame_list, frame_list[1:]):
            if previous.frame == current.frame:
                raise CoreValidationError(f"检测帧号重复: {current.frame}")

        self._next_track_id = 1
        self.stats = TrackStats()
        confirmed: list[_TrackState] = []
        tentative: list[_TrackState] = []
        active: list[_TrackState] = []  # creation order (tentative + confirmed)
        total = total_frames if total_frames is not None else len(frame_list)
        processed = 0
        prediction_mode = params.prediction
        max_missing = params.max_missing_frames

        def drop_tentative(state: _TrackState) -> None:
            self.stats.deleted_tentative += 1
            if state in tentative:
                tentative.remove(state)
            if state in active:
                active.remove(state)

        try:
            for det in frame_list:
                if cancel is not None and cancel.is_set():
                    raise OperationCancelled("视频跟踪已取消")
                frame = int(det.frame)
                processed += 1

                # Expire tracks that have been missing for too long before matching
                expired = [
                    state for state in active if frame - state.last_obs_frame > max_missing
                ]
                for state in expired:
                    active.remove(state)
                    if state.track_id is None:
                        drop_tentative(state)

                if not active:
                    matched_pairs: list[tuple[_TrackState, int]] = []
                    unmatched_detections = list(range(len(det)))
                else:
                    # Predict active tracks to the current frame
                    for state in active:
                        dt = frame - state.state_frame
                        if dt < 0:
                            dt = 0
                        if state.kalman is not None:
                            if dt > 0:
                                state.kalman.predict(float(dt))
                            state.predicted_x, state.predicted_y = state.kalman.position
                        else:
                            state.predicted_x, state.predicted_y = state.last_x, state.last_y
                        state.state_frame = frame

                    n_tracks = len(active)
                    n_dets = len(det)
                    if n_dets == 0:
                        matched_pairs = []
                        unmatched_detections = []
                    else:
                        cost = np.full((n_tracks, n_dets), _LARGE_COST, dtype=np.float64)
                        det_xs = det.xs.astype(np.float64)
                        det_ys = det.ys.astype(np.float64)
                        for ti, state in enumerate(active):
                            distances = np.hypot(
                                det_xs - state.predicted_x,
                                det_ys - state.predicted_y,
                            )
                            valid = distances <= params.search_radius_px
                            cost[ti, valid] = distances[valid]
                        rows, cols = linear_sum_assignment(cost)
                        matched_pairs = []
                        used_cols: set[int] = set()
                        for row, col in zip(rows.tolist(), cols.tolist()):
                            if cost[row, col] < _LARGE_COST / 2.0:
                                matched_pairs.append((active[row], col))
                                used_cols.add(col)
                        unmatched_detections = [i for i in range(n_dets) if i not in used_cols]

                matched_state_ids = {id(state) for state, _ in matched_pairs}
                for state in tentative:
                    if id(state) not in matched_state_ids:
                        state.hits = 0
                for state, det_index in matched_pairs:
                    x = float(det.xs[det_index])
                    y = float(det.ys[det_index])
                    if state.kalman is not None:
                        state.kalman.update(x, y)
                        state.predicted_x, state.predicted_y = state.kalman.position
                    else:
                        state.predicted_x, state.predicted_y = x, y
                    if state.track_id is None and frame - state.last_obs_frame > 1:
                        # A gap in detections breaks the consecutive-hit requirement.
                        state.hits = 0
                    state.observations.append((frame, x, y))
                    state.last_obs_frame = frame
                    state.state_frame = frame
                    state.hits += 1
                    if state.track_id is None and state.hits >= params.min_confirm_frames:
                        self._confirm(state, confirmed)
                        if state in tentative:
                            tentative.remove(state)

                for det_index in unmatched_detections:
                    x = float(det.xs[det_index])
                    y = float(det.ys[det_index])
                    state = _TrackState()
                    state.observations.append((frame, x, y))
                    state.last_obs_frame = frame
                    state.state_frame = frame
                    state.hits = 1
                    if params.min_confirm_frames <= 1:
                        state.track_id = self._next_track_id
                        self._next_track_id += 1
                        confirmed.append(state)
                    else:
                        tentative.append(state)
                    state.initialize_filter(
                        params.process_noise, params.measurement_noise, prediction_mode
                    )
                    active.append(state)

                if progress is not None:
                    progress(processed, total)
        except OperationCancelled:
            raise

        # Unconfirmed tentatives at end are dropped
        for state in list(tentative):
            if state.track_id is None:
                self.stats.deleted_tentative += 1
        tentative.clear()
        self.stats.confirmed = len(confirmed)
        self.stats.tentative = 0

        tracks: list[Track] = []
        for state in sorted(confirmed, key=lambda item: item.track_id):
            obs = state.observations
            frames_arr = np.asarray([item[0] for item in obs], dtype=np.int32)
            xs_arr = np.asarray([item[1] for item in obs], dtype=np.float32)
            ys_arr = np.asarray([item[2] for item in obs], dtype=np.float32)
            sources = np.full(len(obs), int(ObservationSource.AUTO), dtype=np.uint8)
            tracks.append(Track(state.track_id, frames_arr, xs_arr, ys_arr, sources))
        result = TrackSet.from_tracks(tracks, next_id=self._next_track_id)
        result.validate()
        return result
