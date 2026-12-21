"""Trajectory motion metrics (vectorized per track)."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

import numpy as np

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import Calibration, TrackSet
from qtracker.core.timebase import TimeBase


@dataclass(frozen=True)
class Units:
    space: Literal["um", "px"]
    speed: Literal["um/s", "px/s"]
    distance: Literal["um", "px"]


UM_UNITS = Units(space="um", speed="um/s", distance="um")
PX_UNITS = Units(space="px", speed="px/s", distance="px")


@dataclass(frozen=True)
class TrackSummary:
    track_id: int
    n_obs: int
    first_frame: int
    last_frame: int
    duration_s: float
    path_length: float
    net_displacement: float
    mean_speed: float
    median_speed: float
    max_speed: float


@dataclass
class MetricsResult:
    units: Units
    px_per_um: float | None
    fps: Fraction
    obs_track_id: np.ndarray
    obs_frame: np.ndarray
    obs_time_s: np.ndarray
    obs_x_px: np.ndarray
    obs_y_px: np.ndarray
    obs_x: np.ndarray
    obs_y: np.ndarray
    obs_dx: np.ndarray
    obs_dy: np.ndarray
    obs_distance: np.ndarray
    obs_dt_s: np.ndarray
    obs_speed: np.ndarray
    obs_angle_deg: np.ndarray
    summaries: dict[int, TrackSummary]


def compute_metrics(
    track_set: TrackSet, timebase: TimeBase, calibration: Calibration
) -> MetricsResult:
    """Compute per-observation kinematics and per-track summaries."""
    if not isinstance(track_set, TrackSet):
        raise CoreValidationError("compute_metrics 需要 TrackSet")
    if not isinstance(timebase, TimeBase):
        raise CoreValidationError("compute_metrics 需要 TimeBase")
    if not isinstance(calibration, Calibration):
        raise CoreValidationError("compute_metrics 需要 Calibration")
    track_set.validate()

    px_per_um = calibration.px_per_um
    calibrated = px_per_um is not None
    units = UM_UNITS if calibrated else PX_UNITS
    space_scale = (1.0 / float(px_per_um)) if calibrated else 1.0

    obs_track_id: list[np.ndarray] = []
    obs_frame: list[np.ndarray] = []
    obs_time_s: list[np.ndarray] = []
    obs_x_px: list[np.ndarray] = []
    obs_y_px: list[np.ndarray] = []
    obs_x: list[np.ndarray] = []
    obs_y: list[np.ndarray] = []
    obs_dx: list[np.ndarray] = []
    obs_dy: list[np.ndarray] = []
    obs_distance: list[np.ndarray] = []
    obs_dt_s: list[np.ndarray] = []
    obs_speed: list[np.ndarray] = []
    obs_angle_deg: list[np.ndarray] = []
    summaries: dict[int, TrackSummary] = {}

    for track in track_set:
        track_id = track.id
        frames = track.frames
        n = len(frames)
        if n == 0:
            continue
        xs_px = track.xs.astype(np.float64)
        ys_px = track.ys.astype(np.float64)
        try:
            times = np.asarray(
                [timebase.time_of(int(frame)) for frame in frames], dtype=np.float64
            )
        except ValueError as exc:
            raise CoreValidationError(f"轨迹 {track_id} 时间戳无效: {exc}") from exc
        xs = xs_px * space_scale
        ys = ys_px * space_scale

        dx = np.full(n, np.nan, dtype=np.float64)
        dy = np.full(n, np.nan, dtype=np.float64)
        distance = np.full(n, np.nan, dtype=np.float64)
        dt_s = np.full(n, np.nan, dtype=np.float64)
        speed = np.full(n, np.nan, dtype=np.float64)
        angle = np.full(n, np.nan, dtype=np.float64)
        if n > 1:
            dts = np.diff(times)
            if np.any(dts <= 0):
                raise CoreValidationError(f"轨迹 {track_id} 存在非递增时间戳，无法计算速度")
            dx[1:] = np.diff(xs)
            dy[1:] = np.diff(ys)
            distance[1:] = np.hypot(dx[1:], dy[1:])
            dt_s[1:] = dts
            speed[1:] = distance[1:] / dts
            angle[1:] = np.degrees(np.arctan2(dx[1:], dy[1:])) % 360.0

        obs_track_id.append(np.full(n, track_id, dtype=np.int32))
        obs_frame.append(frames.astype(np.int32, copy=False))
        obs_time_s.append(times)
        obs_x_px.append(xs_px.astype(np.float32))
        obs_y_px.append(ys_px.astype(np.float32))
        obs_x.append(xs.astype(np.float32))
        obs_y.append(ys.astype(np.float32))
        obs_dx.append(dx)
        obs_dy.append(dy)
        obs_distance.append(distance)
        obs_dt_s.append(dt_s)
        obs_speed.append(speed)
        obs_angle_deg.append(angle)

        if n > 1:
            valid_speeds = speed[1:]
            path_length = float(np.sum(distance[1:]))
            net_displacement = float(np.hypot(xs[-1] - xs[0], ys[-1] - ys[0]))
            mean_speed = float(np.mean(valid_speeds))
            median_speed = float(np.median(valid_speeds))
            max_speed = float(np.max(valid_speeds))
        else:
            path_length = 0.0
            net_displacement = 0.0
            mean_speed = float("nan")
            median_speed = float("nan")
            max_speed = float("nan")
        summaries[track_id] = TrackSummary(
            track_id=track_id,
            n_obs=n,
            first_frame=int(frames[0]),
            last_frame=int(frames[-1]),
            duration_s=float(times[-1] - times[0]),
            path_length=path_length,
            net_displacement=net_displacement,
            mean_speed=mean_speed,
            median_speed=median_speed,
            max_speed=max_speed,
        )

    def _cat(parts: list[np.ndarray], dtype) -> np.ndarray:
        if not parts:
            return np.empty(0, dtype=dtype)
        return np.concatenate(parts).astype(dtype, copy=False)

    return MetricsResult(
        units=units,
        px_per_um=float(px_per_um) if calibrated else None,
        fps=timebase.fps,
        obs_track_id=_cat(obs_track_id, np.int32),
        obs_frame=_cat(obs_frame, np.int32),
        obs_time_s=_cat(obs_time_s, np.float64),
        obs_x_px=_cat(obs_x_px, np.float32),
        obs_y_px=_cat(obs_y_px, np.float32),
        obs_x=_cat(obs_x, np.float32),
        obs_y=_cat(obs_y, np.float32),
        obs_dx=_cat(obs_dx, np.float64),
        obs_dy=_cat(obs_dy, np.float64),
        obs_distance=_cat(obs_distance, np.float64),
        obs_dt_s=_cat(obs_dt_s, np.float64),
        obs_speed=_cat(obs_speed, np.float64),
        obs_angle_deg=_cat(obs_angle_deg, np.float64),
        summaries=summaries,
    )
