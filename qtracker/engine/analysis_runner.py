"""Pure background-thread runners for analysis and preview (no Qt dependency)."""

from __future__ import annotations

import logging
import math
import multiprocessing
import os
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Sequence

import numpy as np
from qtracker.core.detection import DetectionPipeline, DetectionFrame, DetectionPreview
from qtracker.core.detection.autotune import AutoTuneResult, SampleBox, autotune_parameters
from qtracker.core.errors import CoreValidationError, FrameOutOfRangeError, OperationCancelled
from qtracker.core.models import ROI, TrackSet
from qtracker.core.params import AnalysisParams, DetectionParams
from qtracker.core.tracking import Tracker
from qtracker.core.video.source import VideoSource, create_source
from qtracker.engine.source_factory import ensure_frame_count

if TYPE_CHECKING:  # pragma: no cover
    from qtracker.engine.tasks import TaskContext

logger = logging.getLogger(__name__)

SourceFactory = Callable[[str | Path], VideoSource]


def default_worker_count() -> int:
    return max(1, min(os.cpu_count() or 4, 8))


def plan_chunks(start: int, end: int, workers: int | None = None) -> list[tuple[int, int]]:
    """Split ``[start, end)`` into contiguous frame chunks for parallel detection."""
    if start < 0:
        raise CoreValidationError(f"起始帧不能为负: {start}")
    if end <= start:
        return []
    total = end - start
    worker_count = default_worker_count() if workers is None else max(1, int(workers))
    target_chunks = worker_count * 4
    chunk_size = max(32, min(128, math.ceil(total / target_chunks)))
    chunks = [(s, min(end, s + chunk_size)) for s in range(start, end, chunk_size)]
    if len(chunks) > target_chunks:
        merged_size = math.ceil(total / target_chunks)
        chunks = [(s, min(end, s + merged_size)) for s in range(start, end, merged_size)]
    return chunks


def _check(task: "TaskContext") -> None:
    check = getattr(task, "check_cancelled", None)
    if callable(check):
        check()
        return
    event = getattr(task, "cancel_event", None)
    if event is not None and event.is_set():
        raise OperationCancelled("任务已取消")


def _report(task: "TaskContext", progress: float | None, message: str = "") -> None:
    report = getattr(task, "report", None)
    if callable(report):
        report(progress, message)


def _detect_chunk_process(
    source_path: str,
    chunk: tuple[int, int],
    detection_dict: dict,
    roi: ROI | None,
    cancel_proxy,
):
    """Top-level process-pool worker for a frame chunk (spawn-safe)."""
    params = DetectionParams.model_validate(detection_dict)
    pipeline = DetectionPipeline(params)
    source = create_source(source_path)
    results = []
    try:
        for frame in source.frames(chunk[0], chunk[1]):
            if cancel_proxy.is_set():
                raise OperationCancelled("视频检测已取消")
            detection = pipeline.detect(frame.rgb, frame.index, roi=roi)
            results.append(
                (
                    int(detection.frame),
                    detection.xs,
                    detection.ys,
                    detection.areas,
                    detection.intensities,
                )
            )
    finally:
        source.close()
    return results


def run_analysis(
    task: "TaskContext",
    *,
    source_path: str | Path,
    params: AnalysisParams,
    source_factory: SourceFactory = create_source,
    workers: int | None = None,
    execution: str = "auto",
) -> TrackSet:
    """Run detection and tracking over the requested frame range.

    ``execution`` is ``auto`` (process pool for large frame ranges to bypass the
    GIL, threads for small ranges), ``thread`` or ``process``. Custom
    ``source_factory`` always uses threads (factories are not spawn-picklable).
    """
    if not isinstance(params, AnalysisParams):
        raise CoreValidationError("run_analysis 需要 AnalysisParams")
    if execution not in ("auto", "thread", "process"):
        raise CoreValidationError(f"无效的 execution 参数: {execution!r}")
    params = params.model_copy(deep=True)
    cancel_event = getattr(task, "cancel_event", None)

    # Probe metadata and resolve exact frame range
    probe = source_factory(source_path)
    try:
        meta = probe.meta
        if params.frame_range is None:
            total = ensure_frame_count(probe, cancel=cancel_event)
            start, end = 0, total
        else:
            if meta.frame_count is None:
                total = ensure_frame_count(probe, cancel=cancel_event)
            else:
                total = int(meta.frame_count)
            frame_range = params.frame_range
            if frame_range.start < 0 or frame_range.end > total or frame_range.start >= frame_range.end:
                raise CoreValidationError(
                    f"帧范围 [{frame_range.start}, {frame_range.end}) 超出视频总帧数 {total}"
                )
            start, end = frame_range.start, frame_range.end
        if params.roi is not None:
            if (
                params.roi.x < 0
                or params.roi.y < 0
                or params.roi.x1 > meta.width
                or params.roi.y1 > meta.height
            ):
                raise CoreValidationError(
                    f"分析 ROI {params.roi.to_list()} 超出视频画面 {meta.width}x{meta.height}"
                )
    finally:
        probe.close()

    total_frames = end - start
    if total_frames <= 0:
        raise CoreValidationError("分析帧范围为空")

    _check(task)
    _report(task, 0.0, "检测中")
    chunks = plan_chunks(start, end, workers)
    if not chunks:
        raise CoreValidationError("无法生成检测分块")
    worker_base = default_worker_count() if workers is None else max(1, int(workers))
    worker_count = max(1, min(worker_base, len(chunks)))

    progress_lock = threading.Lock()
    done_frames = 0
    detections: list[DetectionFrame] = []
    use_process = (
        execution == "process"
        and source_factory is create_source
        and worker_count > 1
    )

    if use_process:
        process_workers = max(1, min(worker_count, max(1, (os.cpu_count() or 4) // 2), 4))
        mp_context = multiprocessing.get_context("spawn")
        manager = mp_context.Manager()
        cancel_proxy = manager.Event()
        parent_cancel = getattr(task, "cancel_event", None)
        stop_watch = threading.Event()

        def watch_cancel() -> None:
            while not stop_watch.is_set():
                if parent_cancel is not None and parent_cancel.is_set():
                    cancel_proxy.set()
                    return
                time.sleep(0.02)

        watcher = threading.Thread(
            target=watch_cancel, name="qtracker-cancel-watch", daemon=True
        )
        watcher.start()
        executor = ProcessPoolExecutor(max_workers=process_workers, mp_context=mp_context)
        detection_dict = params.detection.model_dump(mode="json")
        futures = [
            executor.submit(
                _detect_chunk_process,
                str(Path(source_path)),
                chunk,
                detection_dict,
                params.roi,
                cancel_proxy,
            )
            for chunk in chunks
        ]
        try:
            for chunk, future in zip(chunks, futures):
                _check(task)
                raw_results = future.result()
                for frame_id, xs, ys, areas, intensities in raw_results:
                    detections.append(
                        DetectionFrame(
                            frame=frame_id,
                            xs=xs,
                            ys=ys,
                            areas=areas,
                            intensities=intensities,
                        )
                    )
                with progress_lock:
                    done_frames += chunk[1] - chunk[0]
                    _report(task, 0.9 * done_frames / total_frames, "检测中")
                _check(task)
        except BaseException:
            cancel_proxy.set()
            for future in futures:
                future.cancel()
            raise
        finally:
            stop_watch.set()
            watcher.join(timeout=0.5)
            if parent_cancel is not None and parent_cancel.is_set():
                cancel_proxy.set()
            executor.shutdown(wait=True, cancel_futures=True)
            try:
                manager.shutdown()
            except Exception:
                pass
    else:
        def detect_chunk(chunk: tuple[int, int]) -> list[DetectionFrame]:
            nonlocal done_frames
            chunk_start, chunk_end = chunk
            pipeline = DetectionPipeline(params.detection)
            source = source_factory(source_path)
            results: list[DetectionFrame] = []
            try:
                for frame in source.frames(chunk_start, chunk_end, cancel=cancel_event):
                    _check(task)
                    if frame.index < start or frame.index >= end:
                        continue
                    detection = pipeline.detect(frame.rgb, frame.index, roi=params.roi)
                    results.append(detection)
                    with progress_lock:
                        done_frames += 1
                        _report(task, 0.9 * done_frames / total_frames, "检测中")
            finally:
                source.close()
            return results

        executor = ThreadPoolExecutor(
            max_workers=worker_count, thread_name_prefix="qtracker-detect"
        )
        futures = [executor.submit(detect_chunk, chunk) for chunk in chunks]
        try:
            for future in futures:
                _check(task)
                detections.extend(future.result())
        except BaseException:
            if cancel_event is not None:
                cancel_event.set()
            for future in futures:
                future.cancel()
            raise
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    _check(task)

    tracker = Tracker(params.tracking)

    def track_progress(done: int, total: int) -> None:
        ratio = (done / total) if total else 0.0
        _report(task, 0.9 + 0.1 * max(0.0, min(1.0, ratio)), "跟踪中")

    track_set = tracker.run(
        detections,
        total_frames=total_frames,
        cancel=cancel_event,
        progress=track_progress,
    )
    track_set.validate()
    _report(task, 1.0, "完成")
    return track_set


def run_preview(
    task: "TaskContext",
    *,
    source_path: str | Path,
    frame_index: int,
    params: AnalysisParams,
    include_mask: bool = True,
    source_factory: SourceFactory = create_source,
) -> DetectionPreview:
    if not isinstance(params, AnalysisParams):
        raise CoreValidationError("run_preview 需要 AnalysisParams")
    if isinstance(frame_index, bool) or not isinstance(frame_index, int) or frame_index < 0:
        raise CoreValidationError(f"预览帧号无效: {frame_index!r}")
    params = params.model_copy(deep=True)
    _check(task)
    source = source_factory(source_path)
    try:
        if source.meta.frame_count is not None and frame_index >= source.meta.frame_count:
            raise FrameOutOfRangeError(
                f"帧号超出视频范围: {frame_index} >= {source.meta.frame_count}"
            )
        frame = source.read_frame(frame_index)
    finally:
        source.close()
    _check(task)
    pipeline = DetectionPipeline(params.detection)
    if include_mask:
        preview = pipeline.preview(frame.rgb, frame_index, roi=params.roi)
    else:
        started = time.perf_counter()
        detection = pipeline.detect(frame.rgb, frame_index, roi=params.roi)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        preview = DetectionPreview(
            frame=frame_index,
            detections=detection,
            mask=None,
            roi=params.roi,
            elapsed_ms=elapsed_ms,
            counts={},
        )
    _report(task, 1.0, "完成")
    return preview


def sample_autotune_indices(
    current_frame: int, frame_count: int, max_frames: int = 3
) -> list[int]:
    """Choose evenly spread frame indices for auto-tuning (always includes current frame)."""
    if frame_count <= 0:
        return [0]
    count = max(1, min(int(max_frames), int(frame_count)))
    candidates = [int(current_frame)]
    if count > 1:
        for i in range(1, count):
            idx = int(round((frame_count - 1) * i / max(1, count - 1)))
            idx = max(0, min(frame_count - 1, idx))
            candidates.append(idx)
    # Deduplicate while keeping order, filling with other frames if duplicates arise
    result: list[int] = []
    for idx in candidates:
        if idx not in result:
            result.append(idx)
    cursor = 0
    while len(result) < count and cursor < frame_count:
        if cursor not in result:
            result.append(cursor)
        cursor += 1
    return result[:count]


def run_autotune(
    task: "TaskContext",
    *,
    source_path: str | Path,
    base_params: AnalysisParams | None = None,
    roi: ROI | None = None,
    samples: Sequence[SampleBox] | None = None,
    frame_indices: Sequence[int] | None = None,
    source_factory: SourceFactory = create_source,
) -> AutoTuneResult:
    """Sample frames from source video and run intelligent parameter inference in background."""
    _check(task)
    _report(task, 0.1, "读取视频样本")
    source = source_factory(source_path)
    frames_rgb: list[np.ndarray] = []
    try:
        meta = source.meta
        total = meta.frame_count
        if total is None or total <= 0:
            total = ensure_frame_count(source, cancel=getattr(task, "cancel_event", None))
        total = int(total or 0)
        if total <= 0:
            raise CoreValidationError("无法读取视频帧信息，无法自动调参")
        if samples:
            if frame_indices:
                chosen = [max(0, min(int(frame_indices[0]), total - 1))]
            else:
                chosen = [0]
        elif frame_indices:
            chosen = [max(0, min(int(i), total - 1)) for i in frame_indices]
        else:
            chosen = sample_autotune_indices(0, total, max_frames=3)
        # Deduplicate preserving order
        unique_indices: list[int] = []
        for idx in chosen:
            if idx not in unique_indices:
                unique_indices.append(idx)
        for pos, idx in enumerate(unique_indices):
            _check(task)
            if samples:
                frame = source.read_frame(idx)
                frames_rgb.append(frame.rgb)
            else:
                # Sequential iteration within one open source is faster than random seeks
                target = idx
                frame_iter = source.frames(idx, idx + 1, cancel=getattr(task, "cancel_event", None))
                got = None
                for item in frame_iter:
                    got = item
                    break
                if got is None:
                    got = source.read_frame(target)
                frames_rgb.append(got.rgb)
            _report(task, 0.15 + 0.25 * (pos + 1) / max(1, len(unique_indices)), "分析画面特征")
    finally:
        source.close()
    _check(task)
    if not frames_rgb:
        raise CoreValidationError("未读取到可用于自动调参的视频帧")
    _report(task, 0.45, "智能推荐参数中")
    result = autotune_parameters(
        frames_rgb,
        roi=roi,
        samples=list(samples) if samples else None,
        base_params=base_params,
        frame_indices=unique_indices,
    )
    _report(task, 1.0, "完成")
    return result
