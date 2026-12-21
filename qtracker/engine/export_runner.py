"""Background video export task (decode -> render -> PyAV encode)."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import cv2
import numpy as np

from qtracker.core.errors import ExportError, OperationCancelled, QTrackerError
from qtracker.core.models import FrameRange
from qtracker.core.render import ViewState, build_display_list
from qtracker.core.video.source import create_source
from qtracker.core.video.writer import (
    ExportResult,
    PyAVVideoWriter,
    VideoExportOptions,
    compute_output_size,
    resolve_video_codec,
)
from qtracker.render import render_offscreen

logger = logging.getLogger(__name__)


def _check(task) -> None:
    check = getattr(task, "check_cancelled", None)
    if callable(check):
        check()
        return
    event = getattr(task, "cancel_event", None)
    if event is not None and event.is_set():
        raise OperationCancelled("导出已取消")


def _report(task, progress: float | None, message: str = "") -> None:
    report = getattr(task, "report", None)
    if callable(report):
        report(progress, message)


def export_video(task, options: VideoExportOptions) -> ExportResult:
    """Export a video in a worker thread. Raises OperationCancelled/ExportError."""
    if not isinstance(options, VideoExportOptions):
        raise ExportError("export_video 需要 VideoExportOptions")
    output_path = Path(options.output_path)
    if not output_path.parent.exists() or not output_path.parent.is_dir():
        raise ExportError(f"输出目录不存在: {output_path.parent}")
    try:
        same_as_source = output_path.resolve() == Path(options.source_path).resolve()
    except OSError:
        same_as_source = False
    if same_as_source:
        raise ExportError(f"输出路径不能与源视频相同: {output_path}")

    # Validate frame range/options before opening writer
    if not isinstance(options.frame_range, FrameRange):
        raise ExportError("frame_range 必须为 FrameRange")
    if options.fps is None or options.fps <= 0:
        raise ExportError(f"输出帧率必须大于 0: {options.fps}")
    ext, codec, container_format, pix_fmt = resolve_video_codec(
        output_path, options.video_codec
    )

    source = None
    writer: PyAVVideoWriter | None = None
    temp_path = output_path.parent / (".part-" + output_path.name)
    succeeded = False
    try:
        try:
            source = create_source(options.source_path)
        except QTrackerError as exc:
            raise ExportError(f"无法打开源视频: {options.source_path} ({exc})", cause=exc) from exc
        meta = source.meta
        cancel_event = getattr(task, "cancel_event", None)
        cancel_for_source = cancel_event if hasattr(cancel_event, "is_set") else None
        if meta.frame_count is not None:
            total_frames = int(meta.frame_count)
        else:
            total_frames = int(source.ensure_index(cancel=cancel_for_source).frame_count)
        frame_range = options.frame_range
        if frame_range.start < 0 or frame_range.end > total_frames or frame_range.start >= frame_range.end:
            raise ExportError(
                f"导出帧范围 [{frame_range.start}, {frame_range.end}) 超出视频总帧数 {total_frames}"
            )

        out_w, out_h = compute_output_size(
            meta.width, meta.height, options.crop, options.scale, pix_fmt
        )

        overlay_enabled = bool(
            options.render_overlay
            and options.display is not None
            and options.tracks is not None
            and options.calibration is not None
            and options.timebase is not None
        )
        if options.render_overlay and not overlay_enabled:
            logger.warning("叠加层导出缺少显示/轨迹/校准/时间轴数据，已回退为仅导出背景")

        try:
            writer = PyAVVideoWriter(
                temp_path,
                width=out_w,
                height=out_h,
                fps=options.fps,
                codec=codec,
                container_format=container_format,
                pix_fmt=pix_fmt,
                quality=options.quality,
            )
        except ExportError:
            raise
        except Exception as exc:
            raise ExportError(f"无法创建视频写入器: {exc}", cause=exc) from exc

        expected_frames = frame_range.count
        written = 0
        started = time.perf_counter()
        _report(task, 0.0, "导出视频")

        for frame in source.frames(
            frame_range.start, frame_range.end, cancel=cancel_for_source
        ):
            _check(task)
            if frame.index < frame_range.start or frame.index >= frame_range.end:
                continue
            if overlay_enabled:
                display_list = build_display_list(
                    options.tracks,
                    frame.index,
                    options.display,
                    options.calibration,
                    options.timebase,
                    view=ViewState(
                        filter_ids=options.filter_ids if options.filter_ids else None
                    ),
                )
                rgb = render_offscreen(
                    frame.rgb,
                    display_list,
                    crop=options.crop,
                    output_size=(out_w, out_h),
                    resolved_fonts=options.resolved_fonts,
                )
            else:
                if options.crop is not None:
                    crop = options.crop
                    background = frame.rgb[crop.y:crop.y1, crop.x:crop.x1]
                else:
                    background = frame.rgb
                if background.shape[0] != out_h or background.shape[1] != out_w:
                    interpolation = (
                        cv2.INTER_AREA if options.scale < 1.0 else cv2.INTER_LINEAR
                    )
                    rgb = cv2.resize(background, (out_w, out_h), interpolation=interpolation)
                else:
                    rgb = np.ascontiguousarray(background)
            _check(task)
            writer.write(rgb)
            written += 1
            if expected_frames > 0:
                _report(task, min(1.0, written / expected_frames), "导出视频")

        if written != expected_frames:
            logger.warning(
                "导出实际帧数 (%s) 与期望帧数 (%s) 不一致", written, expected_frames
            )
        _check(task)
        writer.close()
        writer = None
        _check(task)
        try:
            os.replace(temp_path, output_path)
        except OSError as exc:
            raise ExportError(f"无法写入目标文件: {output_path} ({exc})", cause=exc) from exc
        succeeded = True
        elapsed = time.perf_counter() - started
        _report(task, 1.0, "导出完成")
        file_size = output_path.stat().st_size if output_path.exists() else 0
        return ExportResult(
            output_path=output_path,
            frames_written=written,
            elapsed_s=elapsed,
            file_size_bytes=file_size,
        )
    except OperationCancelled:
        raise
    except ExportError:
        raise
    except Exception as exc:
        logger.exception("导出视频失败: %s", output_path)
        raise ExportError(f"导出视频失败: {exc}", cause=exc) from exc
    finally:
        if writer is not None:
            try:
                writer.abort()
            except Exception:
                pass
        if source is not None:
            try:
                source.close()
            except Exception:
                pass
        if not succeeded and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                logger.warning("无法清理导出临时文件: %s", temp_path)
