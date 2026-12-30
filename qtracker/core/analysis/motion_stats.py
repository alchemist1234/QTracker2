"""Scientific motion statistics: MSD, diffusion, drift correction and distributions."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from qtracker.core.errors import CoreValidationError
from qtracker.core.models import Calibration, Track, TrackSet
from qtracker.core.timebase import TimeBase


@dataclass(frozen=True)
class MotionAnalysisOptions:
    compute_msd: bool = True
    msd_max_lag: int | None = None
    compute_diffusion: bool = True
    compute_angle_distribution: bool = True
    compute_vector_field: bool = True
    compute_density_heatmap: bool = True
    drift_correction: bool = False
    estimate_drift: bool = False
    speed_smoothing: str = "none"
    smoothing_window: int = 5
    smoothing_polyorder: int = 2
    angle_bins: int = 36
    grid_size: int = 16

    def __post_init__(self) -> None:
        if self.msd_max_lag is not None and self.msd_max_lag < 1:
            raise CoreValidationError("msd_max_lag 必须 >= 1")
        if self.speed_smoothing not in ("none", "local_poly"):
            raise CoreValidationError("speed_smoothing 仅支持 none/local_poly")
        if self.smoothing_window < 3 or self.smoothing_window % 2 == 0:
            raise CoreValidationError("smoothing_window 必须为 >=3 的奇数")
        if self.smoothing_polyorder < 1 or self.smoothing_polyorder >= self.smoothing_window:
            raise CoreValidationError("smoothing_polyorder 必须在 1..smoothing_window-1 之间")
        if self.angle_bins < 1:
            raise CoreValidationError("angle_bins 必须 >= 1")
        if self.grid_size < 1:
            raise CoreValidationError("grid_size 必须 >= 1")


@dataclass(frozen=True)
class MSDCurve:
    track_id: int
    lag_frames: np.ndarray
    lag_time_s: np.ndarray
    msd: np.ndarray
    n_pairs: np.ndarray


@dataclass(frozen=True)
class TrackDiffusion:
    track_id: int
    diffusion_coefficient: float | None
    anomalous_exponent: float | None


@dataclass(frozen=True)
class DriftEstimate:
    frames: np.ndarray
    drift_x: np.ndarray
    drift_y: np.ndarray
    method: str = "median_interframe"


@dataclass(frozen=True)
class AngleHistogram:
    bin_edges: np.ndarray
    counts: np.ndarray
    fractions: np.ndarray


@dataclass(frozen=True)
class VectorField:
    grid_size: int
    x_range: tuple[float, float]
    y_range: tuple[float, float]
    center_x: np.ndarray
    center_y: np.ndarray
    mean_dx: np.ndarray
    mean_dy: np.ndarray
    mean_speed: np.ndarray
    counts: np.ndarray


@dataclass
class MotionAnalysisResult:
    options: MotionAnalysisOptions
    msd: dict[int, MSDCurve] = field(default_factory=dict)
    msd_global: MSDCurve | None = None
    diffusion: dict[int, TrackDiffusion] = field(default_factory=dict)
    drift: DriftEstimate | None = None
    corrected_tracks: TrackSet | None = None
    angle_histogram: AngleHistogram | None = None
    vector_field: VectorField | None = None
    density_heatmap: np.ndarray | None = None
    density_x_edges: np.ndarray | None = None
    density_y_edges: np.ndarray | None = None
    smoothed_speed: dict[int, np.ndarray] = field(default_factory=dict)
    space_unit: str = "px"


def _times_for_track(track: Track, timebase: TimeBase) -> np.ndarray:
    try:
        return np.asarray([timebase.time_of(int(f)) for f in track.frames], dtype=np.float64)
    except ValueError as exc:
        raise CoreValidationError(f"轨迹 {track.id} 时间轴无效: {exc}") from exc


def _msd_for_track(
    track: Track,
    times: np.ndarray,
    space_scale: float,
    max_lag: int,
) -> MSDCurve | None:
    frames = np.asarray(track.frames, dtype=np.int64)
    xs = np.asarray(track.xs, dtype=np.float64) * space_scale
    ys = np.asarray(track.ys, dtype=np.float64) * space_scale
    if frames.size < 2:
        return None
    span = int(frames[-1] - frames[0])
    limit = min(max_lag, span)
    if limit < 1:
        return None
    lag_frames: list[int] = []
    lag_times: list[float] = []
    msds: list[float] = []
    n_pairs: list[int] = []
    for lag in range(1, limit + 1):
        targets = frames + lag
        pos = np.searchsorted(frames, targets)
        valid = (pos < frames.size) & (frames[np.minimum(pos, frames.size - 1)] == targets)
        if not np.any(valid):
            continue
        i = np.flatnonzero(valid)
        j = pos[valid]
        dt = times[j] - times[i]
        good = dt > 0
        if not np.any(good):
            continue
        i = i[good]
        j = j[good]
        dt = dt[good]
        sq = (xs[j] - xs[i]) ** 2 + (ys[j] - ys[i]) ** 2
        lag_frames.append(lag)
        lag_times.append(float(np.mean(dt)))
        msds.append(float(np.mean(sq)))
        n_pairs.append(int(i.size))
    if not lag_frames:
        return None
    return MSDCurve(
        track_id=track.id,
        lag_frames=np.asarray(lag_frames, dtype=np.int32),
        lag_time_s=np.asarray(lag_times, dtype=np.float64),
        msd=np.asarray(msds, dtype=np.float64),
        n_pairs=np.asarray(n_pairs, dtype=np.int64),
    )


def _fit_diffusion(curve: MSDCurve) -> TrackDiffusion:
    dt = curve.lag_time_s
    msd = curve.msd
    valid = np.isfinite(dt) & np.isfinite(msd) & (dt > 0) & (msd >= 0)
    diffusion = None
    alpha = None
    if int(np.count_nonzero(valid)) >= 2:
        slope = float(np.polyfit(dt[valid], msd[valid], 1)[0])
        diffusion = slope / 4.0
        positive = valid & (msd > 0)
        if int(np.count_nonzero(positive)) >= 2:
            alpha = float(np.polyfit(np.log(dt[positive]), np.log(msd[positive]), 1)[0])
    return TrackDiffusion(
        track_id=curve.track_id,
        diffusion_coefficient=diffusion,
        anomalous_exponent=alpha,
    )


def _combine_global_msd(curves: list[MSDCurve]) -> MSDCurve | None:
    if not curves:
        return None
    lags: dict[int, list[tuple[float, float, int]]] = {}
    for curve in curves:
        for lag, time_s, msd, n in zip(
            curve.lag_frames.tolist(),
            curve.lag_time_s.tolist(),
            curve.msd.tolist(),
            curve.n_pairs.tolist(),
            strict=False,
        ):
            lags.setdefault(int(lag), []).append((float(time_s), float(msd), int(n)))
    out_lag: list[int] = []
    out_time: list[float] = []
    out_msd: list[float] = []
    out_n: list[int] = []
    for lag in sorted(lags):
        items = lags[lag]
        weights = np.asarray([max(1, n) for _, _, n in items], dtype=np.float64)
        out_lag.append(lag)
        out_time.append(float(np.average([t for t, _, _ in items], weights=weights)))
        out_msd.append(float(np.average([m for _, m, _ in items], weights=weights)))
        out_n.append(int(weights.sum()))
    return MSDCurve(
        track_id=0,
        lag_frames=np.asarray(out_lag, dtype=np.int32),
        lag_time_s=np.asarray(out_time, dtype=np.float64),
        msd=np.asarray(out_msd, dtype=np.float64),
        n_pairs=np.asarray(out_n, dtype=np.int64),
    )


def estimate_drift(track_set: TrackSet, max_frame: int | None = None) -> DriftEstimate:
    """Estimate global translational drift from median per-frame track displacements."""
    deltas: dict[int, list[tuple[float, float]]] = {}
    max_seen = 0
    for track in track_set:
        frames = np.asarray(track.frames, dtype=np.int64)
        if frames.size == 0:
            continue
        max_seen = max(max_seen, int(frames[-1]))
        xs = np.asarray(track.xs, dtype=np.float64)
        ys = np.asarray(track.ys, dtype=np.float64)
        for i in range(frames.size - 1):
            df = int(frames[i + 1] - frames[i])
            if df != 1:
                continue
            deltas.setdefault(int(frames[i]), []).append((float(xs[i + 1] - xs[i]), float(ys[i + 1] - ys[i])))
    end = max(max_seen, int(max_frame or 0))
    frames = np.arange(end + 1, dtype=np.int32)
    drift_x = np.zeros(end + 1, dtype=np.float64)
    drift_y = np.zeros(end + 1, dtype=np.float64)
    if not deltas:
        return DriftEstimate(frames=frames, drift_x=drift_x, drift_y=drift_y)
    known_frames = sorted(deltas)
    step_x: list[float] = []
    step_y: list[float] = []
    for frame in known_frames:
        vals = np.asarray(deltas[frame], dtype=np.float64)
        step_x.append(float(np.median(vals[:, 0])))
        step_y.append(float(np.median(vals[:, 1])))
    sample_frames = np.asarray(known_frames, dtype=np.float64)
    all_frames = np.arange(end + 1, dtype=np.float64)
    interp_x = np.interp(all_frames, sample_frames, np.asarray(step_x))
    interp_y = np.interp(all_frames, sample_frames, np.asarray(step_y))
    interp_x[all_frames < sample_frames[0]] = 0.0
    interp_y[all_frames < sample_frames[0]] = 0.0
    after = all_frames > sample_frames[-1]
    interp_x[after] = 0.0
    interp_y[after] = 0.0
    cumulative_x = np.cumsum(interp_x)
    cumulative_y = np.cumsum(interp_y)
    for idx in range(1, end + 1):
        drift_x[idx] = cumulative_x[idx - 1]
        drift_y[idx] = cumulative_y[idx - 1]
    return DriftEstimate(frames=frames, drift_x=drift_x, drift_y=drift_y)


def apply_drift_correction(track_set: TrackSet, drift: DriftEstimate) -> TrackSet:
    max_len = len(drift.frames)
    corrected: list[Track] = []
    for track in track_set:
        frames = np.asarray(track.frames, dtype=np.int64)
        dx = np.zeros(frames.size, dtype=np.float64)
        dy = np.zeros(frames.size, dtype=np.float64)
        valid = (frames >= 0) & (frames < max_len)
        dx[valid] = drift.drift_x[frames[valid]]
        dy[valid] = drift.drift_y[frames[valid]]
        corrected.append(
            Track(
                track.id,
                track.frames,
                np.asarray(track.xs, dtype=np.float64) - dx,
                np.asarray(track.ys, dtype=np.float64) - dy,
                track.sources,
            )
        )
    return TrackSet.from_tracks(corrected, next_id=track_set.next_id)


def _smooth_track_speed(
    track: Track,
    times: np.ndarray,
    window: int,
    polyorder: int,
    space_scale: float = 1.0,
) -> np.ndarray:
    xs = np.asarray(track.xs, dtype=np.float64) * space_scale
    ys = np.asarray(track.ys, dtype=np.float64) * space_scale
    n = xs.size
    speed = np.full(n, np.nan, dtype=np.float64)
    if n < 2:
        return speed
    if n < 3:
        dts = np.diff(times)
        dist = np.hypot(np.diff(xs), np.diff(ys))
        good = dts > 0
        speed[1:][good] = dist[good] / dts[good]
        return speed
    win = min(int(window), n if n % 2 == 1 else max(3, n - 1))
    if win % 2 == 0:
        win = win - 1
    if win < 3:
        win = 3 if n >= 3 else n
    half = win // 2
    order = min(int(polyorder), win - 1)
    t = np.arange(-half, half + 1, dtype=np.float64)
    weights = np.linalg.pinv(np.vander(t, order + 1, increasing=True))[0]
    x_pad = np.pad(xs, (half, half), mode="edge")
    y_pad = np.pad(ys, (half, half), mode="edge")
    sx = np.convolve(x_pad, weights[::-1], mode="valid")
    sy = np.convolve(y_pad, weights[::-1], mode="valid")
    dts = np.diff(times)
    good = dts > 0
    dist = np.hypot(np.diff(sx), np.diff(sy))
    speed[1:][good] = dist[good] / dts[good]
    return speed


def _angle_histogram(track_set: TrackSet, bins: int) -> AngleHistogram:
    angles: list[np.ndarray] = []
    for track in track_set:
        xs = np.asarray(track.xs, dtype=np.float64)
        ys = np.asarray(track.ys, dtype=np.float64)
        if xs.size < 2:
            continue
        dx = np.diff(xs)
        dy = np.diff(ys)
        angles.append(np.degrees(np.arctan2(dx, dy)) % 360.0)
    edges = np.linspace(0.0, 360.0, bins + 1)
    if not angles:
        return AngleHistogram(edges, np.zeros(bins, dtype=np.int64), np.zeros(bins, dtype=np.float64))
    all_angles = np.concatenate(angles)
    counts, _ = np.histogram(all_angles, bins=edges)
    total = max(1, int(counts.sum()))
    return AngleHistogram(edges, counts.astype(np.int64), counts.astype(np.float64) / total)


def _vector_and_density(
    track_set: TrackSet,
    grid_size: int,
    timebase: TimeBase,
    space_scale: float = 1.0,
) -> tuple[VectorField | None, np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    xs_all: list[np.ndarray] = []
    ys_all: list[np.ndarray] = []
    prev_x_all: list[np.ndarray] = []
    prev_y_all: list[np.ndarray] = []
    dx_all: list[np.ndarray] = []
    dy_all: list[np.ndarray] = []
    for track in track_set:
        xs = np.asarray(track.xs, dtype=np.float64) * space_scale
        ys = np.asarray(track.ys, dtype=np.float64) * space_scale
        if xs.size == 0:
            continue
        xs_all.append(xs)
        ys_all.append(ys)
        if xs.size >= 2:
            times = _times_for_track(track, timebase)
            dt = np.diff(times)
            good = dt > 0
            if np.any(good):
                prev_x_all.append(xs[:-1][good])
                prev_y_all.append(ys[:-1][good])
                dx_all.append(np.diff(xs)[good] / dt[good])
                dy_all.append(np.diff(ys)[good] / dt[good])
    if not xs_all:
        return None, None, None, None
    xs = np.concatenate(xs_all)
    ys = np.concatenate(ys_all)
    dxs = np.concatenate(dx_all) if dx_all else np.zeros(0, dtype=np.float64)
    dys = np.concatenate(dy_all) if dy_all else np.zeros(0, dtype=np.float64)
    prev_x = np.concatenate(prev_x_all) if prev_x_all else np.zeros(0, dtype=np.float64)
    prev_y = np.concatenate(prev_y_all) if prev_y_all else np.zeros(0, dtype=np.float64)
    xmin, xmax = float(xs.min()), float(xs.max())
    ymin, ymax = float(ys.min()), float(ys.max())
    if xmax <= xmin:
        xmax = xmin + 1.0
    if ymax <= ymin:
        ymax = ymin + 1.0
    x_edges = np.linspace(xmin, xmax, grid_size + 1)
    y_edges = np.linspace(ymin, ymax, grid_size + 1)
    counts, _, _ = np.histogram2d(xs, ys, bins=(x_edges, y_edges))
    center_x = 0.5 * (x_edges[:-1] + x_edges[1:])
    center_y = 0.5 * (y_edges[:-1] + y_edges[1:])
    dx_grid = np.zeros((grid_size, grid_size), dtype=np.float64)
    dy_grid = np.zeros((grid_size, grid_size), dtype=np.float64)
    speed_grid = np.zeros((grid_size, grid_size), dtype=np.float64)
    pair_grid = np.zeros((grid_size, grid_size), dtype=np.float64)
    if dxs.size:
        prev_bx = np.clip(np.searchsorted(x_edges, prev_x, side="right") - 1, 0, grid_size - 1)
        prev_by = np.clip(np.searchsorted(y_edges, prev_y, side="right") - 1, 0, grid_size - 1)
        np.add.at(dx_grid, (prev_bx, prev_by), dxs)
        np.add.at(dy_grid, (prev_bx, prev_by), dys)
        np.add.at(speed_grid, (prev_bx, prev_by), np.hypot(dxs, dys))
        np.add.at(pair_grid, (prev_bx, prev_by), 1.0)
    nonzero = pair_grid > 0
    mean_dx = np.divide(dx_grid, pair_grid, out=np.zeros_like(dx_grid), where=nonzero)
    mean_dy = np.divide(dy_grid, pair_grid, out=np.zeros_like(dx_grid), where=nonzero)
    mean_speed = np.divide(speed_grid, pair_grid, out=np.zeros_like(dx_grid), where=nonzero)
    field = VectorField(
        grid_size=grid_size,
        x_range=(xmin, xmax),
        y_range=(ymin, ymax),
        center_x=np.broadcast_to(center_x[:, None], (grid_size, grid_size)).copy(),
        center_y=np.broadcast_to(center_y[None, :], (grid_size, grid_size)).copy(),
        mean_dx=mean_dx,
        mean_dy=mean_dy,
        mean_speed=mean_speed,
        counts=counts.astype(np.int64),
    )
    return field, counts, x_edges, y_edges


def compute_motion_stats(
    track_set: TrackSet,
    timebase: TimeBase,
    calibration: Calibration,
    options: MotionAnalysisOptions | None = None,
) -> MotionAnalysisResult:
    """Compute MSD/diffusion/drift/distributions for a TrackSet."""
    if not isinstance(track_set, TrackSet):
        raise CoreValidationError("compute_motion_stats 需要 TrackSet")
    if not isinstance(timebase, TimeBase):
        raise CoreValidationError("compute_motion_stats 需要 TimeBase")
    if not isinstance(calibration, Calibration):
        raise CoreValidationError("compute_motion_stats 需要 Calibration")
    opts = options or MotionAnalysisOptions()
    track_set.validate()
    space_scale = 1.0 / float(calibration.px_per_um) if calibration.px_per_um else 1.0
    result = MotionAnalysisResult(options=opts, space_unit="um" if calibration.px_per_um else "px")
    working = track_set
    if opts.drift_correction or opts.estimate_drift:
        drift = estimate_drift(track_set)
        result.drift = drift
        if opts.drift_correction:
            result.corrected_tracks = apply_drift_correction(track_set, drift)
            working = result.corrected_tracks

    curves: list[MSDCurve] = []
    for track in working:
        times = _times_for_track(track, timebase)
        if opts.compute_msd or opts.compute_diffusion:
            max_lag = opts.msd_max_lag or 100
            curve = _msd_for_track(track, times, space_scale, max_lag)
            if curve is not None:
                curves.append(curve)
                if opts.compute_msd:
                    result.msd[track.id] = curve
                if opts.compute_diffusion:
                    result.diffusion[track.id] = _fit_diffusion(curve)
        if opts.speed_smoothing == "local_poly":
            result.smoothed_speed[track.id] = _smooth_track_speed(
                track,
                times,
                opts.smoothing_window,
                opts.smoothing_polyorder,
                space_scale=space_scale,
            )
    if opts.compute_msd:
        result.msd_global = _combine_global_msd(curves)
    if opts.compute_angle_distribution:
        result.angle_histogram = _angle_histogram(working, opts.angle_bins)
    if opts.compute_vector_field or opts.compute_density_heatmap:
        field, density, x_edges, y_edges = _vector_and_density(working, opts.grid_size, timebase, space_scale)
        if opts.compute_vector_field:
            result.vector_field = field
        if opts.compute_density_heatmap:
            result.density_heatmap = density
            result.density_x_edges = x_edges
            result.density_y_edges = y_edges
    return result


def motion_stats_to_dict(result: MotionAnalysisResult) -> dict:
    """Serialize motion stats to JSON-friendly dict."""
    payload: dict = {"options": result.options.__dict__, "space_unit": result.space_unit}
    if result.msd_global is not None:
        payload["msd_global"] = {
            "lag_frames": result.msd_global.lag_frames.tolist(),
            "lag_time_s": result.msd_global.lag_time_s.tolist(),
            "msd": result.msd_global.msd.tolist(),
            "n_pairs": result.msd_global.n_pairs.tolist(),
        }
    payload["msd"] = {
        str(tid): {
            "lag_frames": curve.lag_frames.tolist(),
            "lag_time_s": curve.lag_time_s.tolist(),
            "msd": curve.msd.tolist(),
            "n_pairs": curve.n_pairs.tolist(),
        }
        for tid, curve in result.msd.items()
    }
    payload["diffusion"] = {
        str(tid): {
            "diffusion_coefficient": diff.diffusion_coefficient,
            "anomalous_exponent": diff.anomalous_exponent,
        }
        for tid, diff in result.diffusion.items()
    }
    if result.drift is not None:
        payload["drift"] = {
            "frames": result.drift.frames.tolist(),
            "drift_x": result.drift.drift_x.tolist(),
            "drift_y": result.drift.drift_y.tolist(),
            "method": result.drift.method,
            "unit": "px",
        }
    if result.angle_histogram is not None:
        payload["angle_histogram"] = {
            "bin_edges": result.angle_histogram.bin_edges.tolist(),
            "counts": result.angle_histogram.counts.tolist(),
            "fractions": result.angle_histogram.fractions.tolist(),
        }
    if result.vector_field is not None:
        vf = result.vector_field
        payload["vector_field"] = {
            "grid_size": vf.grid_size,
            "x_range": list(vf.x_range),
            "y_range": list(vf.y_range),
            "center_x": vf.center_x.tolist(),
            "center_y": vf.center_y.tolist(),
            "mean_dx": vf.mean_dx.tolist(),
            "mean_dy": vf.mean_dy.tolist(),
            "mean_speed": vf.mean_speed.tolist(),
            "counts": vf.counts.tolist(),
        }
    if result.smoothed_speed:
        payload["smoothed_speed"] = {str(tid): values.tolist() for tid, values in result.smoothed_speed.items()}
    if result.density_heatmap is not None:
        payload["density"] = {
            "x_edges": result.density_x_edges.tolist() if result.density_x_edges is not None else None,
            "y_edges": result.density_y_edges.tolist() if result.density_y_edges is not None else None,
            "counts": result.density_heatmap.tolist(),
        }
    return _json_safe(payload)


def _json_safe(value):
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if np.isfinite(number) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    return value
