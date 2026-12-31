"""Multi-object tracker using Kalman prediction and Hungarian assignment."""

from __future__ import annotations

import contextlib
import logging
import math
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components as sparse_connected_components

from qtracker.core.detection.result import DetectionFrame
from qtracker.core.errors import CoreValidationError, OperationCancelled
from qtracker.core.models import ObservationSource, Track, TrackSet
from qtracker.core.params import TrackingParams

logger = logging.getLogger(__name__)

_LARGE_COST = 1e9
_MAHALANOBIS_GATE_95 = 5.991464547107979
# Below this matrix size scipy's Hungarian solver is faster than graph
# decomposition overhead; above it, gated bipartite components are solved
# independently (equivalent maximum-cardinality/min-cost matching).
_COMPONENT_MATRIX_THRESHOLD = 50_000


@dataclass
class TrackStats:
    confirmed: int = 0
    tentative: int = 0
    deleted_tentative: int = 0
    id_switches: int = 0  # identity metric; populated by benchmark evaluation harness
    stitched_fragments: int = 0


@dataclass(eq=False)
class _TrackState:
    observations: list[tuple[int, float, float]] = field(default_factory=list)
    last_obs_frame: int = -1
    hits: int = 0
    track_id: int | None = None
    area_ema: float | None = None
    intensity_ema: float | None = None


def _stabilize_arrays(p00: np.ndarray, p01: np.ndarray, p11: np.ndarray):
    p00 = np.maximum(p00, 1e-12)
    p11 = np.maximum(p11, 1e-12)
    max_p01 = np.sqrt(p00 * p11)
    mask = (max_p01 > 0) & (np.abs(p01) > max_p01 * 0.999999)
    if mask.any():
        p01 = np.where(mask, np.copysign(max_p01 * 0.999999, p01), p01)
    return p00, p01, p11


def _assign_full(distances: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    cost = np.full(distances.shape, _LARGE_COST, dtype=np.float64)
    cost[valid] = distances[valid]
    rows, cols = linear_sum_assignment(cost)
    keep = cost[rows, cols] < _LARGE_COST / 2.0
    return rows[keep].astype(np.int64, copy=False), cols[keep].astype(np.int64, copy=False)


def _assign_components(distances: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Solve gated matching independently on each bipartite connected component."""
    n_tracks, n_dets = distances.shape
    edge_rows, edge_cols = np.nonzero(valid)
    if edge_rows.size == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    graph = coo_matrix(
        (
            np.ones(edge_rows.size, dtype=np.int8),
            (edge_rows, n_tracks + edge_cols),
        ),
        shape=(n_tracks + n_dets, n_tracks + n_dets),
    )
    n_comp, labels = sparse_connected_components(graph, directed=False)
    row_labels = labels[:n_tracks]
    col_labels = labels[n_tracks:]
    row_groups: dict[int, list[int]] = {}
    col_groups: dict[int, list[int]] = {}
    for row in np.flatnonzero(valid.any(axis=1)).tolist():
        row_groups.setdefault(int(row_labels[row]), []).append(row)
    for col in np.flatnonzero(valid.any(axis=0)).tolist():
        col_groups.setdefault(int(col_labels[col]), []).append(col)
    out_rows: list[int] = []
    out_cols: list[int] = []
    for comp, rows in row_groups.items():
        cols = col_groups.get(comp)
        if not cols:
            continue
        if len(rows) == 1:
            row = rows[0]
            candidates = np.asarray(cols, dtype=np.int64)
            candidates = candidates[valid[row, candidates]]
            if candidates.size:
                best = candidates[int(np.argmin(distances[row, candidates]))]
                out_rows.append(row)
                out_cols.append(int(best))
            continue
        if len(cols) == 1:
            col = cols[0]
            candidates = np.asarray(rows, dtype=np.int64)
            candidates = candidates[valid[candidates, col]]
            if candidates.size:
                best = candidates[int(np.argmin(distances[candidates, col]))]
                out_rows.append(int(best))
                out_cols.append(col)
            continue
        row_arr = np.asarray(rows, dtype=np.int64)
        col_arr = np.asarray(cols, dtype=np.int64)
        sub_dist = distances[np.ix_(row_arr, col_arr)]
        sub_valid = valid[np.ix_(row_arr, col_arr)]
        cost = np.full(sub_dist.shape, _LARGE_COST, dtype=np.float64)
        cost[sub_valid] = sub_dist[sub_valid]
        sub_rows, sub_cols = linear_sum_assignment(cost)
        keep = cost[sub_rows, sub_cols] < _LARGE_COST / 2.0
        for r, c in zip(sub_rows[keep].tolist(), sub_cols[keep].tolist(), strict=False):
            out_rows.append(int(row_arr[r]))
            out_cols.append(int(col_arr[c]))
    if not out_rows:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    row_array = np.asarray(out_rows, dtype=np.int64)
    col_array = np.asarray(out_cols, dtype=np.int64)
    order = np.argsort(row_array, kind="stable")
    return row_array[order], col_array[order]


def _gated_assignment(distances: np.ndarray, valid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if distances.size == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    row_degree = valid.sum(axis=1)
    col_degree = valid.sum(axis=0)
    max_row = int(row_degree.max())
    max_col = int(col_degree.max())
    if max_row == 0 or max_col == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    if max_row <= 1 and max_col <= 1:
        # Every feasible row/column has a single candidate: direct matching is
        # both maximum-cardinality and minimum-cost.
        rows, cols = np.nonzero(valid)
        return rows.astype(np.int64, copy=False), cols.astype(np.int64, copy=False)
    if distances.size > _COMPONENT_MATRIX_THRESHOLD:
        return _assign_components(distances, valid)
    return _assign_full(distances, valid)


class Tracker:
    """Detections -> trajectories using global assignment and track lifecycle."""

    def __init__(self, params: TrackingParams):
        if not isinstance(params, TrackingParams):
            raise CoreValidationError("Tracker 需要 TrackingParams")
        if params.adaptive_gate and params.prediction != "constant_velocity":
            raise CoreValidationError("adaptive_gate 需要 prediction='constant_velocity'")
        self.params = params.model_copy(deep=True)
        self.stats = TrackStats()

    def _confirm(self, state: _TrackState, confirmed: list[_TrackState]) -> None:
        state.track_id = self._next_track_id
        self._next_track_id += 1
        confirmed.append(state)

    def _stitch_tracks(self, tracks: list[Track]) -> list[Track]:
        """Chronologically join fragments across gaps using a time-window index."""
        params = self.params
        gap_limit = int(params.stitch_max_gap_frames)
        max_dist = float(params.search_radius_px) * 2.0

        def endpoint_velocity(track: Track) -> tuple[float, float]:
            if len(track.xs) >= 2:
                df_prev = max(1, int(track.frames[-1] - track.frames[-2]))
                return (
                    float(track.xs[-1] - track.xs[-2]) / df_prev,
                    float(track.ys[-1] - track.ys[-2]) / df_prev,
                )
            return 0.0, 0.0

        ordered = sorted(tracks, key=lambda tr: (int(tr.frames[0]) if len(tr) else 0, tr.id))
        chains: dict[int, Track] = {}
        end_index: list[tuple[int, int]] = []
        for track in ordered:
            if len(track) == 0:
                chains[track.id] = track
                end_index.append((0, track.id))
                end_index.sort()
                continue
            right_start = int(track.frames[0])
            import bisect

            lo = bisect.bisect_right(end_index, (right_start - gap_limit, -1))
            hi = bisect.bisect_left(end_index, (right_start, 10**12))
            best: tuple[float, int] | None = None
            for _end_frame, chain_id in end_index[lo:hi]:
                chain = chains.get(chain_id)
                if chain is None or len(chain) == 0:
                    continue
                gap = right_start - int(chain.frames[-1])
                if gap <= 0 or gap > gap_limit:
                    continue
                vx, vy = endpoint_velocity(chain)
                pred_x = float(chain.xs[-1]) + vx * gap
                pred_y = float(chain.ys[-1]) + vy * gap
                dist = math.hypot(float(track.xs[0]) - pred_x, float(track.ys[0]) - pred_y)
                gate = max_dist * max(1.0, min(3.0, gap / max(1, params.max_missing_frames)))
                if dist <= gate and (best is None or dist < best[0]):
                    best = (dist, chain_id)
            if best is None:
                chains[track.id] = track
                bisect.insort(end_index, (int(track.frames[-1]), track.id))
                continue
            chain_id = best[1]
            chain = chains[chain_id]
            old_end = int(chain.frames[-1])
            end_index.remove((old_end, chain_id))
            frames = np.concatenate([chain.frames, track.frames])
            xs = np.concatenate([chain.xs, track.xs])
            ys = np.concatenate([chain.ys, track.ys])
            sources = np.concatenate([chain.sources, track.sources])
            order = np.argsort(frames, kind="stable")
            merged = Track._from_trusted(
                chain.id,
                frames[order],
                xs[order],
                ys[order],
                sources[order],
            )
            chains[chain_id] = merged
            bisect.insort(end_index, (int(merged.frames[-1]), chain_id))
            self.stats.stitched_fragments += 1
        return sorted(chains.values(), key=lambda tr: tr.id)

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
        for previous, current in zip(frame_list, frame_list[1:], strict=False):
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
        batch_kalman = prediction_mode == "constant_velocity"
        max_missing = params.max_missing_frames
        process_noise = float(params.process_noise)
        measurement_noise = float(params.measurement_noise)
        measurement_r = measurement_noise**2
        init_p00 = measurement_noise
        init_p11 = (measurement_noise * 4.0) ** 2
        search_radius = float(params.search_radius_px)
        min_confirm = int(params.min_confirm_frames)

        # Filter state is kept in arrays aligned with ``active`` (same math as
        # Kalman2D, batched across active tracks). All active tracks share the
        # same state_frame (the last processed frame), so dt is scalar.
        fx = np.empty(0, dtype=np.float64)
        fy = np.empty(0, dtype=np.float64)
        fvx = np.empty(0, dtype=np.float64)
        fvy = np.empty(0, dtype=np.float64)
        fp00 = np.empty(0, dtype=np.float64)
        fp01 = np.empty(0, dtype=np.float64)
        fp11 = np.empty(0, dtype=np.float64)
        last_frame: int | None = None

        try:
            for det in frame_list:
                if cancel is not None and cancel.is_set():
                    raise OperationCancelled("视频跟踪已取消")
                frame = int(det.frame)
                processed += 1
                det_xs_list = det.xs.tolist()
                det_ys_list = det.ys.tolist()

                # Expire tracks that have been missing for too long before matching
                if active:
                    keep_list = [frame - state.last_obs_frame <= max_missing for state in active]
                    if not all(keep_list):
                        keep_arr = np.asarray(keep_list, dtype=bool)
                        for state, keep in zip(active, keep_list, strict=False):
                            if not keep and state.track_id is None:
                                self.stats.deleted_tentative += 1
                                with contextlib.suppress(ValueError):
                                    tentative.remove(state)
                        active = [state for state, keep in zip(active, keep_list, strict=False) if keep]
                        if batch_kalman:
                            fx = fx[keep_arr]
                            fy = fy[keep_arr]
                            fvx = fvx[keep_arr]
                            fvy = fvy[keep_arr]
                            fp00 = fp00[keep_arr]
                            fp01 = fp01[keep_arr]
                            fp11 = fp11[keep_arr]
                        else:
                            fx = fx[keep_arr]
                            fy = fy[keep_arr]

                n_old = len(active)
                if n_old:
                    dt = float(frame - last_frame) if last_frame is not None and frame > last_frame else 0.0
                    if batch_kalman and dt > 0.0:
                        # Vectorized Kalman2D.predict identical to scalar arithmetic.
                        dt2 = dt * dt
                        dt3 = dt2 * dt
                        dt4 = dt2 * dt2
                        fx = fx + fvx * dt
                        fy = fy + fvy * dt
                        p00 = fp00 + 2.0 * dt * fp01 + dt2 * fp11 + process_noise * dt4 / 4.0
                        p01 = fp01 + dt * fp11 + process_noise * dt3 / 2.0
                        p11 = fp11 + process_noise * dt2
                        fp00, fp01, fp11 = _stabilize_arrays(p00, p01, p11)
                    pred_x = fx
                    pred_y = fy

                    n_dets = len(det)
                    matched_rows = np.empty(0, dtype=np.int64)
                    matched_cols = np.empty(0, dtype=np.int64)
                    if n_dets == 0:
                        unmatched_detections: list[int] = []
                    else:
                        det_xs64 = det.xs.astype(np.float64)
                        det_ys64 = det.ys.astype(np.float64)
                        distances = np.hypot(
                            det_xs64[None, :] - pred_x[:, None],
                            det_ys64[None, :] - pred_y[:, None],
                        )
                        valid = distances <= search_radius
                        if params.adaptive_gate and batch_kalman:
                            dx = det_xs64[None, :] - pred_x[:, None]
                            dy = det_ys64[None, :] - pred_y[:, None]
                            variance = np.maximum(fp00 + measurement_r, 1e-12)
                            mahal2 = (dx**2 + dy**2) / variance[:, None]
                            valid = valid & (mahal2 <= _MAHALANOBIS_GATE_95)
                        cost = distances
                        if params.appearance_weight > 0 and n_old and n_dets:
                            det_areas = np.asarray(det.areas, dtype=np.float64)
                            det_ints = np.asarray(det.intensities, dtype=np.float64)
                            area_ema = np.asarray(
                                [state.area_ema if state.area_ema is not None else np.nan for state in active],
                                dtype=np.float64,
                            )
                            int_ema = np.asarray(
                                [
                                    state.intensity_ema if state.intensity_ema is not None else np.nan
                                    for state in active
                                ],
                                dtype=np.float64,
                            )
                            area_diff = np.zeros((n_old, n_dets), dtype=np.float64)
                            int_diff = np.zeros((n_old, n_dets), dtype=np.float64)
                            known_area = np.isfinite(area_ema)
                            if np.any(known_area):
                                denom = np.maximum(
                                    np.abs(area_ema[known_area, None]) + np.abs(det_areas[None, :]), 1e-6
                                )
                                area_diff[known_area] = np.abs(area_ema[known_area, None] - det_areas[None, :]) / denom
                            known_int = np.isfinite(int_ema)
                            if np.any(known_int):
                                denom = np.maximum(np.abs(int_ema[known_int, None]) + np.abs(det_ints[None, :]), 1e-6)
                                int_diff[known_int] = np.abs(int_ema[known_int, None] - det_ints[None, :]) / denom
                            feature_cost = 0.5 * (area_diff + int_diff)
                            cost = distances + float(params.appearance_weight) * search_radius * feature_cost
                        matched_rows, matched_cols = _gated_assignment(cost, valid)
                        if matched_rows.size:
                            if batch_kalman:
                                mx = det_xs64[matched_cols]
                                my = det_ys64[matched_cols]
                                cur_x = fx[matched_rows]
                                cur_y = fy[matched_rows]
                                cur_vx = fvx[matched_rows]
                                cur_vy = fvy[matched_rows]
                                cur_p00 = fp00[matched_rows]
                                cur_p01 = fp01[matched_rows]
                                cur_p11 = fp11[matched_rows]
                                s = cur_p00 + measurement_r
                                s = np.where(s <= 0, measurement_r, s)
                                k0 = cur_p00 / s
                                k1 = cur_p01 / s
                                innovation_x = mx - cur_x
                                innovation_y = my - cur_y
                                new_x = cur_x + k0 * innovation_x
                                new_y = cur_y + k0 * innovation_y
                                new_vx = cur_vx + k1 * innovation_x
                                new_vy = cur_vy + k1 * innovation_y
                                new_p00 = cur_p00 - k0 * cur_p00
                                new_p01 = cur_p01 - k0 * cur_p01
                                new_p11 = cur_p11 - k1 * cur_p01
                                new_p00, new_p01, new_p11 = _stabilize_arrays(new_p00, new_p01, new_p11)
                                fx[matched_rows] = new_x
                                fy[matched_rows] = new_y
                                fvx[matched_rows] = new_vx
                                fvy[matched_rows] = new_vy
                                fp00[matched_rows] = new_p00
                                fp01[matched_rows] = new_p01
                                fp11[matched_rows] = new_p11
                            else:
                                fx[matched_rows] = det_xs64[matched_cols]
                                fy[matched_rows] = det_ys64[matched_cols]
                            used_cols = np.zeros(n_dets, dtype=bool)
                            used_cols[matched_cols] = True
                            unmatched_detections = np.flatnonzero(~used_cols).tolist()
                        else:
                            unmatched_detections = list(range(n_dets))

                    if tentative:
                        matched_state_ids = {id(active[row]) for row in matched_rows.tolist()}
                        for state in tentative:
                            if id(state) not in matched_state_ids:
                                state.hits = 0

                    for row, det_index in zip(matched_rows.tolist(), matched_cols.tolist(), strict=False):
                        state = active[row]
                        x = det_xs_list[det_index]
                        y = det_ys_list[det_index]
                        if params.appearance_weight > 0 and len(det.areas) > det_index:
                            area_val = float(det.areas[det_index])
                            state.area_ema = (
                                area_val if state.area_ema is None else 0.7 * state.area_ema + 0.3 * area_val
                            )
                        if params.appearance_weight > 0 and len(det.intensities) > det_index:
                            int_val = float(det.intensities[det_index])
                            state.intensity_ema = (
                                int_val if state.intensity_ema is None else 0.7 * state.intensity_ema + 0.3 * int_val
                            )
                        if state.track_id is None:
                            if frame - state.last_obs_frame > 1:
                                # A gap in detections breaks the consecutive-hit requirement.
                                state.hits = 0
                            state.observations.append((frame, x, y))
                            state.last_obs_frame = frame
                            state.hits += 1
                            if state.hits >= min_confirm:
                                self._confirm(state, confirmed)
                                if state in tentative:
                                    tentative.remove(state)
                        else:
                            state.observations.append((frame, x, y))
                            state.last_obs_frame = frame
                else:
                    unmatched_detections = list(range(len(det)))

                if unmatched_detections:
                    unmatched_arr = np.asarray(unmatched_detections, dtype=np.int64)
                    new_states: list[_TrackState] = []
                    for det_index in unmatched_detections:
                        x = det_xs_list[det_index]
                        y = det_ys_list[det_index]
                        state = _TrackState()
                        state.observations.append((frame, x, y))
                        state.last_obs_frame = frame
                        state.hits = 1
                        if params.appearance_weight > 0 and len(det.areas) > det_index:
                            state.area_ema = float(det.areas[det_index])
                        if params.appearance_weight > 0 and len(det.intensities) > det_index:
                            state.intensity_ema = float(det.intensities[det_index])
                        if min_confirm <= 1:
                            state.track_id = self._next_track_id
                            self._next_track_id += 1
                            confirmed.append(state)
                        else:
                            tentative.append(state)
                        new_states.append(state)
                    active.extend(new_states)
                    if batch_kalman:
                        new_x = det.xs.astype(np.float64)[unmatched_arr]
                        new_y = det.ys.astype(np.float64)[unmatched_arr]
                        new_count = int(unmatched_arr.size)
                        fx = np.concatenate([fx, new_x])
                        fy = np.concatenate([fy, new_y])
                        fvx = np.concatenate([fvx, np.zeros(new_count, dtype=np.float64)])
                        fvy = np.concatenate([fvy, np.zeros(new_count, dtype=np.float64)])
                        fp00 = np.concatenate([fp00, np.full(new_count, init_p00, dtype=np.float64)])
                        fp01 = np.concatenate([fp01, np.zeros(new_count, dtype=np.float64)])
                        fp11 = np.concatenate([fp11, np.full(new_count, init_p11, dtype=np.float64)])
                    else:
                        new_x = det.xs.astype(np.float64)[unmatched_arr]
                        new_y = det.ys.astype(np.float64)[unmatched_arr]
                        fx = np.concatenate([fx, new_x])
                        fy = np.concatenate([fy, new_y])

                last_frame = frame
                if progress is not None:
                    progress(processed, total)
        except OperationCancelled:
            raise

        # Unconfirmed tentatives at end are dropped
        deleted = 0
        for state in tentative:
            if state.track_id is None:
                deleted += 1
        self.stats.deleted_tentative += deleted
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
            tracks.append(Track._from_trusted(state.track_id, frames_arr, xs_arr, ys_arr, sources))
        if params.stitch_tracklets and len(tracks) > 1:
            tracks = self._stitch_tracks(tracks)
            self.stats.confirmed = len(tracks)
        result = TrackSet._from_trusted_tracks(tracks, next_id=self._next_track_id)
        result.validate()
        return result
