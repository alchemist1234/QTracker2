"""Quality-control summary for analyzed tracks."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import ObservationSource, TrackSet


@dataclass(frozen=True)
class QCReport:
    track_count: int
    observation_count: int
    gap_rate: float
    total_frames_span: int
    auto_observations: int
    manual_observations: int
    interpolated_observations: int
    detection_frames: int = 0
    total_detections: int = 0
    rejected_area: int = 0
    rejected_too_small: int = 0
    rejected_too_large: int = 0
    stitched_fragments: int = 0
    low_confidence_tracks: int = 0
    autotune_score: float | None = None
    confidence_threshold: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_qc(
    track_set: TrackSet,
    *,
    track_stats=None,
    detection_counts: dict[str, int] | None = None,
    detection_frames: int = 0,
    total_detections: int = 0,
    autotune_score: float | None = None,
    track_confidences: dict[int, float] | None = None,
    confidence_threshold: float = 0.5,
) -> QCReport:
    """Build a deterministic QC report from a TrackSet and optional analysis metadata."""
    if not isinstance(track_set, TrackSet):
        raise CoreValidationError("compute_qc 需要 TrackSet")
    track_set.validate()
    observations = 0
    span_total = 0
    auto_obs = manual_obs = interp_obs = 0
    for track in track_set:
        n = len(track)
        observations += n
        if n:
            span_total += int(track.frames[-1] - track.frames[0] + 1)
        sources = np.asarray(track.sources)
        auto_obs += int(np.count_nonzero(sources == int(ObservationSource.AUTO)))
        manual_obs += int(np.count_nonzero(sources == int(ObservationSource.MANUAL)))
        interp_obs += int(np.count_nonzero(sources == int(ObservationSource.INTERPOLATED)))
    gap_rate = float(max(0, span_total - observations) / span_total) if span_total > 0 else 0.0
    counts = detection_counts or {}
    low_conf = 0
    if track_confidences:
        valid_ids = set(track_set.ids())
        low_conf = sum(
            1
            for tid, value in track_confidences.items()
            if tid in valid_ids and float(value) < float(confidence_threshold)
        )
    stitched = int(getattr(track_stats, "stitched_fragments", 0) or 0)
    return QCReport(
        track_count=len(track_set),
        observation_count=observations,
        gap_rate=gap_rate,
        total_frames_span=span_total,
        auto_observations=auto_obs,
        manual_observations=manual_obs,
        interpolated_observations=interp_obs,
        detection_frames=int(detection_frames),
        total_detections=int(total_detections),
        rejected_area=int(counts.get("rejected_area", 0)),
        rejected_too_small=int(counts.get("rejected_too_small", 0)),
        rejected_too_large=int(counts.get("rejected_too_large", 0)),
        stitched_fragments=stitched,
        low_confidence_tracks=int(low_conf),
        autotune_score=float(autotune_score) if autotune_score is not None else None,
        confidence_threshold=float(confidence_threshold),
    )
