"""Temporary adapter exposing legacy ParticlePositions methods over core.TrackSet."""

from __future__ import annotations

import logging
from fractions import Fraction
from typing import Dict, Iterable, List, Tuple

import numpy as np

from qtracker.core.analysis import compute_metrics
from qtracker.core.errors import CoreValidationError
from qtracker.core.models import (
    Calibration,
    ObservationSource,
    TrackSet,
    VideoMeta,
)
from qtracker.core.timebase import TimeBase
from qtracker.core.tracking import edits
from src.model.models import AnalyzeResult

logger = logging.getLogger(__name__)


def _fraction_fps(fps) -> Fraction:
    if isinstance(fps, Fraction):
        return fps
    if isinstance(fps, int):
        return Fraction(fps)
    return Fraction(str(float(fps))).limit_denominator(1_000_000)


class TrackSetAdapter:
    """Implements the legacy ParticlePositions method surface on top of TrackSet."""

    def __init__(self, settings, track_set: TrackSet | None = None):
        self.settings = settings
        self.track_set: TrackSet = track_set if isinstance(track_set, TrackSet) else TrackSet()
        self._metrics_cache_key = None
        self._metrics_cache = None

    # ----- data management ----------------------------------------------
    def load_track_set(self, track_set: TrackSet) -> None:
        if not isinstance(track_set, TrackSet):
            raise CoreValidationError("load_track_set 需要 TrackSet")
        self.track_set = track_set
        self._clear_cache()

    def clear(self) -> None:
        self.track_set = TrackSet()
        self._clear_cache()

    def _clear_cache(self) -> None:
        self._metrics_cache_key = None
        self._metrics_cache = None

    def get_track_set(self) -> TrackSet:
        return self.track_set

    # ----- legacy editing surface ---------------------------------------
    def add_particle(self, frame: int, particle_id: int, pos) -> int:
        try:
            result = edits.set_observation(
                self.track_set,
                int(particle_id),
                int(frame),
                float(pos[0]),
                float(pos[1]),
                source=ObservationSource.MANUAL,
            )
        except CoreValidationError:
            logger.warning("添加粒子失败: frame=%s, id=%s, pos=%s", frame, particle_id, pos)
            return int(particle_id)
        self._clear_cache()
        return result

    def remove_particle(self, frame: int, particle_id: int) -> None:
        track = self.track_set.get(int(particle_id))
        if track is None or track.index_of(int(frame)) is None:
            return
        try:
            edits.delete_observations(self.track_set, int(frame), [int(particle_id)])
        except CoreValidationError:
            logger.debug("删除粒子失败: frame=%s, id=%s", frame, particle_id)
        self._clear_cache()

    def remove_particles(self, frame: int, particle_ids: Iterable[int]) -> None:
        ids = [int(pid) for pid in particle_ids if self.track_set.get(int(pid)) is not None]
        if not ids:
            return
        try:
            edits.delete_observations(self.track_set, int(frame), ids)
        except CoreValidationError:
            logger.debug("批量删除粒子失败: frame=%s, ids=%s", frame, ids)
        self._clear_cache()

    def move_particle_by(self, frame: int, particle_id: int, vector) -> None:
        track = self.track_set.get(int(particle_id))
        if track is None or track.index_of(int(frame)) is None:
            return
        try:
            edits.move_observation(
                self.track_set, int(particle_id), int(frame), float(vector[0]), float(vector[1])
            )
        except CoreValidationError:
            logger.debug("移动粒子失败: frame=%s, id=%s", frame, particle_id)
        self._clear_cache()

    def move_particles_by(self, frame: int, particle_ids: Iterable[int], vector) -> None:
        dx, dy = float(vector[0]), float(vector[1])
        changed = False
        for particle_id in particle_ids:
            track = self.track_set.get(int(particle_id))
            if track is None or track.index_of(int(frame)) is None:
                continue
            try:
                edits.move_observation(self.track_set, int(particle_id), int(frame), dx, dy)
                changed = True
            except CoreValidationError:
                continue
        if changed:
            self._clear_cache()

    def remove_frame_particles(self, frame: int) -> None:
        ids = self.track_set.tracks_in_frame(int(frame))
        if not ids:
            return
        try:
            edits.delete_observations(self.track_set, int(frame), ids)
        except CoreValidationError:
            logger.debug("清空帧粒子失败: frame=%s", frame)
        self._clear_cache()

    def add_frame_particles(self, frame: int, particles: Dict[int, Tuple[float, float]]) -> None:
        changed = False
        for particle_id, pos in particles.items():
            try:
                edits.set_observation(
                    self.track_set,
                    int(particle_id),
                    int(frame),
                    float(pos[0]),
                    float(pos[1]),
                    source=ObservationSource.MANUAL,
                )
                changed = True
            except CoreValidationError:
                logger.debug("写入帧粒子失败: frame=%s, id=%s", frame, particle_id)
        if changed:
            self._clear_cache()

    def combine_particles(self, particle_ids: Iterable[int]) -> List[int]:
        ids = [int(pid) for pid in particle_ids]
        if len(ids) <= 1:
            return []
        existing = [pid for pid in ids if self.track_set.get(pid) is not None]
        if len(existing) <= 1:
            return []
        try:
            keep_id = edits.merge_tracks(self.track_set, existing)
        except CoreValidationError:
            logger.warning("合并粒子失败: ids=%s", ids)
            return []
        self._clear_cache()
        track = self.track_set.get(keep_id)
        if track is None:
            return []
        return [int(frame) for frame in track.frames.tolist()]

    def next_frame(self, frame: int, particle_id: int) -> int | None:
        track = self.track_set.get(int(particle_id))
        if track is None or len(track) == 0:
            return None
        pos = int(np.searchsorted(track.frames, int(frame), side="right"))
        if pos < len(track.frames):
            return int(track.frames[pos])
        return None

    # ----- legacy query surface -----------------------------------------
    def get_frame_particles(
        self, frame: int, particle_ids: Iterable[int] | None = None
    ) -> Dict[int, Tuple[float, float]]:
        filter_ids = set(int(pid) for pid in particle_ids) if particle_ids else None
        particles = self.track_set.frame_tracks(int(frame))
        if filter_ids is None:
            return particles
        return {pid: pos for pid, pos in particles.items() if pid in filter_ids}

    def get_particles_before_frame(
        self, frame: int, particle_ids: Iterable[int] | None = None
    ) -> Dict[int, List[Tuple[float, float, int]]]:
        filter_ids = set(int(pid) for pid in particle_ids) if particle_ids else None
        frame = int(frame)
        result: Dict[int, List[Tuple[float, float, int]]] = {}
        for track in self.track_set:
            if track.index_of(frame) is None:
                continue
            if filter_ids is not None and track.id not in filter_ids:
                continue
            end = int(np.searchsorted(track.frames, frame, side="right"))
            result[track.id] = [
                (float(track.xs[i]), float(track.ys[i]), int(track.frames[i]))
                for i in range(end)
            ]
        return result

    def _metrics(self, fps: float, scale: float):
        fps_fraction = _fraction_fps(fps)
        scale_value = float(scale) if scale and scale > 0 else None
        key = (id(self.track_set), self.track_set.revision, fps_fraction, scale_value)
        if self._metrics_cache_key == key and self._metrics_cache is not None:
            return self._metrics_cache
        meta = VideoMeta(width=1, height=1, fps=fps_fraction, frame_count=None)
        timebase = TimeBase(meta)
        calibration = Calibration(px_per_um=scale_value)
        result = compute_metrics(self.track_set, timebase, calibration)
        self._metrics_cache_key = key
        self._metrics_cache = result
        return result

    def analyze_particle_data(
        self, fps: float, scale: float, particle_ids=None
    ) -> Dict[int, List[AnalyzeResult]]:
        all_ids = self.get_all_particle_ids()
        if isinstance(particle_ids, int):
            ids = [int(particle_ids)]
        elif isinstance(particle_ids, list):
            ids = [int(pid) for pid in particle_ids] if particle_ids else list(all_ids)
        else:
            ids = list(all_ids)

        metrics = self._metrics(fps, scale)
        grouped: Dict[int, List[AnalyzeResult]] = {tid: [] for tid in all_ids}
        n = len(metrics.obs_track_id)
        for i in range(n):
            track_id = int(metrics.obs_track_id[i])
            frame = int(metrics.obs_frame[i])
            row = AnalyzeResult(frame + 1, track_id)
            dt = float(metrics.obs_dt_s[i])
            row.duration = dt if np.isfinite(dt) else 0.0
            row.x_px = float(metrics.obs_x_px[i])
            row.y_px = float(metrics.obs_y_px[i])
            row.x_micro = float(metrics.obs_x[i])
            row.y_micro = float(metrics.obs_y[i])
            distance = float(metrics.obs_distance[i])
            row.distance = distance if np.isfinite(distance) else 0.0
            angle = float(metrics.obs_angle_deg[i])
            row.angle = angle if np.isfinite(angle) else 0.0
            grouped.setdefault(track_id, []).append(row)
        return {tid: grouped.get(tid, []) for tid in ids}

    def get_all_particle_ids(self) -> List[int]:
        return self.track_set.ids()

    def max_particle_id(self) -> int:
        ids = self.track_set.ids()
        return max(ids) if ids else 0

    def has_particles(self) -> bool:
        return len(self.track_set) > 0 and self.track_set.all_observation_count() > 0
