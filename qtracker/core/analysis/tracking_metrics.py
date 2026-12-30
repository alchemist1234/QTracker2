"""Tracking identity metrics (IDF1/MOTA/IDSW) against ground-truth tracks."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
from scipy.optimize import linear_sum_assignment

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import TrackSet


@dataclass(frozen=True)
class TrackingMetrics:
    idf1: float
    mota: float
    id_switches: int
    tp: int
    fp: int
    fn: int
    gt_observations: int
    pred_observations: int
    match_threshold_px: float

    def to_dict(self) -> dict:
        return asdict(self)


def _by_frame(track_set: TrackSet) -> dict[int, list[tuple[int, float, float]]]:
    frames: dict[int, list[tuple[int, float, float]]] = {}
    for track in track_set:
        for i, frame in enumerate(track.frames.tolist()):
            frames.setdefault(int(frame), []).append((int(track.id), float(track.xs[i]), float(track.ys[i])))
    return frames


def compute_tracking_metrics(
    ground_truth: TrackSet,
    predicted: TrackSet,
    *,
    match_threshold_px: float = 5.0,
) -> TrackingMetrics:
    if not isinstance(ground_truth, TrackSet) or not isinstance(predicted, TrackSet):
        raise CoreValidationError("compute_tracking_metrics 需要 TrackSet")
    if match_threshold_px <= 0:
        raise CoreValidationError("match_threshold_px 必须 > 0")
    gt_frames = _by_frame(ground_truth)
    pred_frames = _by_frame(predicted)
    gt_obs = sum(len(v) for v in gt_frames.values())
    pred_obs = sum(len(v) for v in pred_frames.values())
    tp = fp = fn = id_switches = 0
    overlap: dict[tuple[int, int], int] = {}
    last_pred_for_gt: dict[int, int] = {}
    for frame in sorted(set(gt_frames) | set(pred_frames)):
        gt = gt_frames.get(frame, [])
        pred = pred_frames.get(frame, [])
        matched_gt: set[int] = set()
        matched_pred: set[int] = set()
        if gt and pred:
            gx = np.asarray([item[1] for item in gt], dtype=np.float64)
            gy = np.asarray([item[2] for item in gt], dtype=np.float64)
            px = np.asarray([item[1] for item in pred], dtype=np.float64)
            py = np.asarray([item[2] for item in pred], dtype=np.float64)
            dist = np.hypot(gx[:, None] - px[None, :], gy[:, None] - py[None, :])
            cost = np.where(dist <= match_threshold_px, dist, 1e9)
            rows, cols = linear_sum_assignment(cost)
            for r, c in zip(rows.tolist(), cols.tolist(), strict=False):
                if dist[r, c] <= match_threshold_px:
                    gid = gt[r][0]
                    pid = pred[c][0]
                    matched_gt.add(r)
                    matched_pred.add(c)
                    tp += 1
                    overlap[(gid, pid)] = overlap.get((gid, pid), 0) + 1
                    previous = last_pred_for_gt.get(gid)
                    if previous is not None and previous != pid:
                        id_switches += 1
                    last_pred_for_gt[gid] = pid
        fn += len(gt) - len(matched_gt)
        fp += len(pred) - len(matched_pred)
    gt_ids = sorted(ground_truth.ids())
    pred_ids = sorted(predicted.ids())
    idtp = 0
    if gt_ids and pred_ids and overlap:
        matrix = np.zeros((len(gt_ids), len(pred_ids)), dtype=np.float64)
        gt_pos = {tid: i for i, tid in enumerate(gt_ids)}
        pred_pos = {tid: j for j, tid in enumerate(pred_ids)}
        for (gid, pid), count in overlap.items():
            if gid in gt_pos and pid in pred_pos:
                matrix[gt_pos[gid], pred_pos[pid]] = count
        rows, cols = linear_sum_assignment(-matrix)
        idtp = int(sum(matrix[r, c] for r, c in zip(rows.tolist(), cols.tolist(), strict=False)))
    idf1 = (2.0 * idtp / (gt_obs + pred_obs)) if (gt_obs + pred_obs) else 1.0
    mota = (1.0 - (fn + fp + id_switches) / gt_obs) if gt_obs else (1.0 if pred_obs == 0 else 0.0)
    return TrackingMetrics(
        idf1=float(idf1),
        mota=float(mota),
        id_switches=int(id_switches),
        tp=int(tp),
        fp=int(fp),
        fn=int(fn),
        gt_observations=int(gt_obs),
        pred_observations=int(pred_obs),
        match_threshold_px=float(match_threshold_px),
    )
