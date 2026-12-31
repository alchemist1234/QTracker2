"""Metrics data export to CSV / JSON / XLSX (Qt-free, task-compatible)."""

from __future__ import annotations

import csv
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import numpy as np

from qtracker.core.analysis import compute_metrics
from qtracker.core.analysis.metrics import MetricsResult
from qtracker.core.analysis.motion_stats import (
    MotionAnalysisOptions,
    MotionAnalysisResult,
    compute_motion_stats,
    motion_stats_to_dict,
)
from qtracker.core.analysis.qc import QCReport, compute_qc
from qtracker.core.errors import ExportError, OperationCancelled
from qtracker.core.models import Calibration, FrameRange, TrackSet
from qtracker.core.timebase import TimeBase

logger = logging.getLogger(__name__)


class DataExportFormat(StrEnum):
    CSV = "csv"
    JSON = "json"
    XLSX = "xlsx"


@dataclass(frozen=True)
class DataExportOptions:
    output_path: Path
    fmt: DataExportFormat
    track_ids: tuple[int, ...] | None = None
    include_summary: bool = True
    write_units: bool = True
    include_motion_stats: bool = False
    include_smoothed_speed: bool = False
    include_qc: bool = False
    detection_counts: dict[str, int] | None = None
    detection_frames: int = 0
    total_detections: int = 0
    track_stats: Any = None
    track_confidences: dict[int, float] | None = None
    confidence_threshold: float = 0.5
    autotune_score: float | None = None
    frame_range: FrameRange | None = None

    def __post_init__(self):
        output = Path(self.output_path)
        object.__setattr__(self, "output_path", output)
        fmt = self.fmt
        if isinstance(fmt, str) and not isinstance(fmt, DataExportFormat):
            try:
                fmt = DataExportFormat(fmt.lower())
            except ValueError as exc:
                raise ExportError(f"不支持的数据导出格式: {fmt!r}") from exc
            object.__setattr__(self, "fmt", fmt)
        if not isinstance(self.fmt, DataExportFormat):
            raise ExportError("无效的数据导出格式")
        if self.frame_range is not None and not isinstance(self.frame_range, FrameRange):
            raise ExportError("frame_range 必须是 FrameRange 或 None")
        if self.track_ids is not None:
            try:
                ids = tuple(int(i) for i in self.track_ids)
            except (TypeError, ValueError) as exc:
                raise ExportError("track_ids 必须是整数序列或 None") from exc
            object.__setattr__(self, "track_ids", ids)


@dataclass(frozen=True)
class ExportDataResult:
    output_path: Path
    fmt: DataExportFormat
    tracks_written: int
    observations_written: int
    elapsed_s: float
    file_size_bytes: int

    @property
    def rows_written(self) -> int:
        return self.observations_written

    @property
    def track_count(self) -> int:
        return self.tracks_written

    @property
    def size_bytes(self) -> int:
        return self.file_size_bytes


def xlsx_available() -> bool:
    try:
        import openpyxl  # noqa: F401

        return True
    except Exception:
        return False


def _check(task) -> None:
    if task is None:
        return
    check = getattr(task, "check_cancelled", None)
    if callable(check):
        check()
        return
    event = getattr(task, "cancel_event", None)
    if event is not None and event.is_set():
        raise OperationCancelled("导出已取消")


def _report(task, progress: float | None, message: str = "") -> None:
    if task is None:
        return
    report = getattr(task, "report", None)
    if callable(report):
        report(progress, message)


def _finite_str(value: float) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not np.isfinite(number):
        return ""
    if number == int(number) and abs(number) < 1e15:
        return str(int(number))
    return f"{number:.6g}"


def _finite_float(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def _unit_suffix(metrics: MetricsResult, write_units: bool) -> tuple[str, str, str]:
    space = metrics.units.space
    space_suffix = f"_{space}" if write_units else ""
    speed_suffix = f"_{metrics.units.speed.replace('/', '_')}" if write_units else ""
    distance_suffix = f"_{metrics.units.distance}" if write_units else ""
    return space_suffix, speed_suffix, distance_suffix


def _headers(
    metrics: MetricsResult,
    write_units: bool,
    prefix: str = "",
    *,
    include_smoothed_speed: bool = False,
) -> list[str]:
    space_sfx, speed_sfx, dist_sfx = _unit_suffix(metrics, write_units)
    # The fixed x_px/y_px columns always carry raw pixels; the canonical x/y
    # columns carry calibrated units (or plain px in uncalibrated exports) and
    # must not duplicate the x_px/y_px names.
    canonical_sfx = "" if space_sfx == "_px" else space_sfx
    headers = [
        f"{prefix}track_id",
        f"{prefix}frame",
        f"{prefix}time_s",
        f"{prefix}x_px",
        f"{prefix}y_px",
        f"{prefix}x{canonical_sfx}",
        f"{prefix}y{canonical_sfx}",
        f"{prefix}dx{canonical_sfx}",
        f"{prefix}dy{canonical_sfx}",
        f"{prefix}distance{dist_sfx}",
        f"{prefix}dt_s",
        f"{prefix}speed{speed_sfx}",
        f"{prefix}angle_deg",
    ]
    if include_smoothed_speed:
        headers.append(f"{prefix}speed_smoothed{speed_sfx}")
    return headers


def _summary_headers(metrics: MetricsResult, write_units: bool) -> list[str]:
    space_sfx, speed_sfx, dist_sfx = _unit_suffix(metrics, write_units)
    return [
        "track_id",
        "n_obs",
        "first_frame",
        "last_frame",
        "duration_s",
        f"path_length{dist_sfx}",
        f"net_displacement{dist_sfx}",
        f"mean_speed{speed_sfx}",
        f"median_speed{speed_sfx}",
        f"max_speed{speed_sfx}",
    ]


def _observation_row(metrics: MetricsResult, index: int) -> list[Any]:
    return [
        int(metrics.obs_track_id[index]),
        int(metrics.obs_frame[index]) + 1,
        _finite_float(metrics.obs_time_s[index]),
        _finite_float(metrics.obs_x_px[index]),
        _finite_float(metrics.obs_y_px[index]),
        _finite_float(metrics.obs_x[index]),
        _finite_float(metrics.obs_y[index]),
        _finite_float(metrics.obs_dx[index]),
        _finite_float(metrics.obs_dy[index]),
        _finite_float(metrics.obs_distance[index]),
        _finite_float(metrics.obs_dt_s[index]),
        _finite_float(metrics.obs_speed[index]),
        _finite_float(metrics.obs_angle_deg[index]),
    ]


def _summary_row(summary) -> list[Any]:
    return [
        int(summary.track_id),
        int(summary.n_obs),
        int(summary.first_frame) + 1,
        int(summary.last_frame) + 1,
        _finite_float(summary.duration_s),
        _finite_float(summary.path_length),
        _finite_float(summary.net_displacement),
        _finite_float(summary.mean_speed),
        _finite_float(summary.median_speed),
        _finite_float(summary.max_speed),
    ]


def _track_slices(metrics: MetricsResult) -> list[tuple[int, int, int]]:
    """Return (track_id, start, end) contiguous slices into observation arrays."""
    result: list[tuple[int, int, int]] = []
    ids = metrics.obs_track_id
    n = len(ids)
    start = 0
    while start < n:
        tid = int(ids[start])
        end = start + 1
        while end < n and int(ids[end]) == tid:
            end += 1
        result.append((tid, start, end))
        start = end
    return result


def _write_csv(
    path: Path,
    metrics: MetricsResult,
    options: DataExportOptions,
    task,
    slices,
    *,
    smoothed: np.ndarray | None = None,
) -> int:
    rows_written = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            _headers(
                metrics,
                options.write_units,
                include_smoothed_speed=options.include_smoothed_speed,
            )
        )
        total = len(slices)
        for idx, (_tid, start, end) in enumerate(slices):
            _check(task)
            for i in range(start, end):
                row = _observation_row(metrics, i)
                if options.include_smoothed_speed:
                    value = _finite_float(smoothed[i]) if smoothed is not None else None
                    row.append(value)
                writer.writerow(["" if v is None else (_finite_str(v) if isinstance(v, float) else v) for v in row])
                rows_written += 1
            _report(task, (idx + 1) / max(1, total), "导出数据")
    return rows_written


def _json_observation(metrics: MetricsResult, index: int) -> dict[str, Any]:
    row = _observation_row(metrics, index)
    keys = [
        "track_id",
        "frame",
        "time_s",
        "x_px",
        "y_px",
        "x",
        "y",
        "dx",
        "dy",
        "distance",
        "dt_s",
        "speed",
        "angle_deg",
    ]
    return dict(zip(keys, row, strict=False))


def _json_summary(summary) -> dict[str, Any]:
    keys = [
        "track_id",
        "n_obs",
        "first_frame",
        "last_frame",
        "duration_s",
        "path_length",
        "net_displacement",
        "mean_speed",
        "median_speed",
        "max_speed",
    ]
    row = _summary_row(summary)
    return dict(zip(keys, row, strict=False))


def _write_json(
    path: Path,
    metrics: MetricsResult,
    options: DataExportOptions,
    task,
    slices,
    tracks_count: int,
    *,
    motion: MotionAnalysisResult | None = None,
    qc: QCReport | None = None,
) -> int:
    rows_written = 0
    payload: dict[str, Any] = {
        "schema_version": 1,
        "exported_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "units": {
            "space": metrics.units.space,
            "speed": metrics.units.speed,
            "distance": metrics.units.distance,
        },
        "calibration": {
            "px_per_um": metrics.px_per_um,
            "fps_num": metrics.fps.numerator,
            "fps_den": metrics.fps.denominator,
        },
        "tracks": [],
    }
    total = len(slices)
    for idx, (tid, start, end) in enumerate(slices):
        _check(task)
        track_payload: dict[str, Any] = {
            "track_id": tid,
            "observations": [_json_observation(metrics, i) for i in range(start, end)],
        }
        rows_written += end - start
        if options.include_summary and tid in metrics.summaries:
            track_payload["summary"] = _json_summary(metrics.summaries[tid])
        payload["tracks"].append(track_payload)
        _report(task, (idx + 1) / max(1, total), "导出数据")
    if motion is not None:
        motion_payload = motion_stats_to_dict(motion)
        if options.include_motion_stats:
            payload["motion"] = motion_payload
        if options.include_smoothed_speed and "smoothed_speed" in motion_payload:
            payload["smoothed_speed"] = motion_payload["smoothed_speed"]
    if options.frame_range is not None:
        payload["frame_range"] = [options.frame_range.start + 1, options.frame_range.end]
    if qc is not None:
        payload["qc"] = qc.to_dict()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
    return rows_written


def _write_xlsx(
    path: Path,
    metrics: MetricsResult,
    options: DataExportOptions,
    task,
    slices,
    tracks_count: int,
    *,
    motion: MotionAnalysisResult | None = None,
    smoothed: np.ndarray | None = None,
    qc: QCReport | None = None,
) -> int:
    try:
        import openpyxl
    except Exception as exc:
        raise ExportError(
            "未安装 openpyxl，无法导出 XLSX；可安装可选依赖或改用 CSV",
            code="export_xlsx_unavailable",
        ) from exc
    workbook = openpyxl.Workbook(write_only=True)
    ws_obs = workbook.create_sheet("Observations")
    headers = _headers(
        metrics,
        options.write_units,
        include_smoothed_speed=options.include_smoothed_speed,
    )
    ws_obs.append(headers)
    rows_written = 0
    total = len(slices)
    for idx, (_tid, start, end) in enumerate(slices):
        _check(task)
        for i in range(start, end):
            row = _observation_row(metrics, i)
            if options.include_smoothed_speed:
                row.append(_finite_float(smoothed[i]) if smoothed is not None else None)
            ws_obs.append(["" if v is None else v for v in row])
            rows_written += 1
        _report(task, (idx + 1) / max(1, total), "导出数据")
    if options.include_summary:
        ws_tracks = workbook.create_sheet("Tracks")
        ws_tracks.append(_summary_headers(metrics, options.write_units))
        for _idx, (tid, _start, _end) in enumerate(slices):
            _check(task)
            summary = metrics.summaries.get(tid)
            if summary is not None:
                ws_tracks.append(["" if v is None else v for v in _summary_row(summary)])
    if motion is not None and options.include_motion_stats:
        ws_motion = workbook.create_sheet("Motion")
        unit = motion.space_unit if options.write_units else "px"
        ws_motion.append(["track_id", f"diffusion_coefficient_{unit}2_s", "anomalous_exponent"])
        for tid, diff in sorted(motion.diffusion.items()):
            ws_motion.append(
                [int(tid), _finite_float(diff.diffusion_coefficient), _finite_float(diff.anomalous_exponent)]
            )
        if motion.msd_global is not None:
            ws_msd = workbook.create_sheet("MSD")
            ws_msd.append(["lag_frames", "lag_time_s", f"msd_{unit}2", "n_pairs"])
            for i in range(len(motion.msd_global.msd)):
                ws_msd.append(
                    [
                        int(motion.msd_global.lag_frames[i]),
                        _finite_float(motion.msd_global.lag_time_s[i]),
                        _finite_float(motion.msd_global.msd[i]),
                        int(motion.msd_global.n_pairs[i]),
                    ]
                )
        if motion.angle_histogram is not None:
            ws_angle = workbook.create_sheet("Angles")
            ws_angle.append(["angle_start_deg", "angle_end_deg", "count", "fraction"])
            for i, count in enumerate(motion.angle_histogram.counts):
                ws_angle.append(
                    [
                        _finite_float(motion.angle_histogram.bin_edges[i]),
                        _finite_float(motion.angle_histogram.bin_edges[i + 1]),
                        int(count),
                        _finite_float(motion.angle_histogram.fractions[i]),
                    ]
                )
        if motion.drift is not None:
            ws_drift = workbook.create_sheet("Drift")
            ws_drift.append(["frame", "drift_x_px", "drift_y_px", "method"])
            for i, frame in enumerate(motion.drift.frames):
                ws_drift.append(
                    [
                        int(frame),
                        _finite_float(motion.drift.drift_x[i]),
                        _finite_float(motion.drift.drift_y[i]),
                        motion.drift.method,
                    ]
                )
    if qc is not None:
        ws_qc = workbook.create_sheet("QC")
        ws_qc.append(["key", "value"])
        for key, value in qc.to_dict().items():
            ws_qc.append([key, value])
    workbook.save(str(path))
    return rows_written


def export_metrics_data(
    task,
    *,
    track_set: TrackSet,
    timebase: TimeBase,
    calibration: Calibration,
    options: DataExportOptions,
) -> ExportDataResult:
    """Export kinematics metrics for a TrackSet to CSV/JSON/XLSX atomically."""
    if not isinstance(options, DataExportOptions):
        raise ExportError("export_metrics_data 需要 DataExportOptions")
    if not isinstance(track_set, TrackSet):
        raise ExportError("track_set 必须是 TrackSet")
    if not isinstance(timebase, TimeBase):
        raise ExportError("timebase 必须是 TimeBase")
    if not isinstance(calibration, Calibration):
        raise ExportError("calibration 必须是 Calibration")

    output_path = Path(options.output_path)
    if not output_path.parent.exists() or not output_path.parent.is_dir():
        raise ExportError(f"输出目录不存在: {output_path.parent}")
    if options.fmt == DataExportFormat.XLSX and not xlsx_available():
        raise ExportError(
            "未安装 openpyxl，无法导出 XLSX；可安装可选依赖或改用 CSV",
            code="export_xlsx_unavailable",
        )

    selected = track_set
    if options.track_ids is not None:
        selected = track_set.subset(options.track_ids)
    if options.frame_range is not None:
        selected = selected.clip_frame_range(options.frame_range)
    selected.validate()
    tracks_count = len(selected)

    _check(task)
    _report(task, 0.0, "导出数据")
    if tracks_count == 0:
        metrics = compute_metrics(selected, timebase, calibration)
        slices: list[tuple[int, int, int]] = []
    else:
        metrics = compute_metrics(selected, timebase, calibration)
        slices = _track_slices(metrics)

    motion: MotionAnalysisResult | None = None
    smoothed: np.ndarray | None = None
    if options.include_motion_stats and options.fmt == DataExportFormat.CSV:
        logger.warning("CSV 导出暂不支持 include_motion_stats 扩展字段，已忽略该选项")
    if options.include_motion_stats or options.include_smoothed_speed:
        _check(task)
        needs_full = options.include_motion_stats and options.fmt != DataExportFormat.CSV
        motion_options = MotionAnalysisOptions(
            compute_msd=needs_full,
            compute_diffusion=needs_full,
            compute_angle_distribution=needs_full,
            compute_vector_field=needs_full,
            compute_density_heatmap=needs_full,
            estimate_drift=needs_full,
            drift_correction=False,
            speed_smoothing="local_poly" if options.include_smoothed_speed else "none",
        )
        motion = compute_motion_stats(selected, timebase, calibration, motion_options)
        if options.include_smoothed_speed and options.fmt in (DataExportFormat.CSV, DataExportFormat.XLSX):
            smoothed = np.full(len(metrics.obs_track_id), np.nan, dtype=np.float64)
            for tid, start, end in slices:
                values = motion.smoothed_speed.get(tid)
                if values is not None and len(values) == end - start:
                    smoothed[start:end] = values

    qc = None
    if options.include_qc and options.fmt == DataExportFormat.CSV:
        logger.warning("CSV 导出暂不支持 include_qc 扩展字段，已忽略该选项")
    elif options.include_qc:
        qc = compute_qc(
            selected,
            track_stats=options.track_stats,
            detection_counts=options.detection_counts,
            detection_frames=options.detection_frames,
            total_detections=options.total_detections,
            track_confidences=options.track_confidences,
            confidence_threshold=options.confidence_threshold,
            autotune_score=options.autotune_score,
        )

    temp_path = output_path.parent / (".part-" + output_path.name)
    started = time.perf_counter()
    succeeded = False
    try:
        _check(task)
        if options.fmt == DataExportFormat.CSV:
            rows_written = _write_csv(temp_path, metrics, options, task, slices, smoothed=smoothed)
        elif options.fmt == DataExportFormat.JSON:
            rows_written = _write_json(temp_path, metrics, options, task, slices, tracks_count, motion=motion, qc=qc)
        else:
            rows_written = _write_xlsx(
                temp_path,
                metrics,
                options,
                task,
                slices,
                tracks_count,
                motion=motion,
                smoothed=smoothed,
                qc=qc,
            )
        _check(task)
        try:
            os.replace(temp_path, output_path)
        except OSError as exc:
            raise ExportError(f"无法写入目标文件: {output_path} ({exc})", cause=exc) from exc
        succeeded = True
        elapsed = time.perf_counter() - started
        _report(task, 1.0, "导出完成")
        return ExportDataResult(
            output_path=output_path,
            fmt=options.fmt,
            tracks_written=tracks_count,
            observations_written=rows_written,
            elapsed_s=elapsed,
            file_size_bytes=output_path.stat().st_size if output_path.exists() else 0,
        )
    except OperationCancelled:
        raise
    except ExportError:
        raise
    except Exception as exc:
        logger.exception("导出数据失败: %s", output_path)
        raise ExportError(f"导出数据失败: {exc}", cause=exc) from exc
    finally:
        if not succeeded and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                logger.warning("无法清理数据导出临时文件: %s", temp_path)
