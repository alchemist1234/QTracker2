"""Pure background-thread runners for analysis and preview (no Qt dependency)."""

from __future__ import annotations

import atexit
import contextlib
import ctypes
import logging
import math
import multiprocessing
import os
import queue
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from qtracker.core.detection import DetectionFrame, DetectionPipeline, DetectionPreview
from qtracker.core.detection.autotune import AutoTuneResult, SampleBox, autotune_parameters
from qtracker.core.errors import CoreValidationError, FrameOutOfRangeError, OperationCancelled
from qtracker.core.models import ROI, TrackSet
from qtracker.core.params import AnalysisParams, DetectionParams
from qtracker.core.tracking import Tracker
from qtracker.core.video.source import VideoIndex, VideoSource, create_source
from qtracker.engine.source_factory import ensure_frame_count

if TYPE_CHECKING:  # pragma: no cover
    from qtracker.engine.tasks import TaskContext

logger = logging.getLogger(__name__)

SourceFactory = Callable[[str | Path], VideoSource]

# Auto mode defaults to threads for typical microscopy videos. Process pools
# are an explicit/advanced option; on non-Windows hosts auto may enable them
# only for very long, pixel-heavy batches after the fixed spawn overhead is
# clearly amortized.
_AUTO_PROCESS_MIN_FRAMES = 18000
_AUTO_PROCESS_MIN_PIXELS = 30_000_000_000
_MAX_PROCESS_WORKERS = 4
_MAX_INFLIGHT_FACTOR = 2
# Measured on the reference 1080p/1000-frame workload: explicit 4-worker spawn
# pool reached ~1100 MB total tree RSS vs ~353 MB for the thread path, and was
# slower due to Windows spawn/import overhead. Auto mode therefore reserves a
# conservative parent footprint and refuses to auto-spawn when >=2 workers do
# not fit in the 672.3 MB reference RSS budget; explicit execution="process"
# remains available for capable hosts (and logs the estimate when over budget).
_AUTO_TREE_RSS_BUDGET_MB = 672.3
_AUTO_PARENT_RESERVE_MB = 360.0
_AUTO_WORKER_RSS_ESTIMATE_MB = 190.0
_PROCESS_STATE: dict[str, object] = {}


def _planned_process_workers(worker_count: int) -> int:
    return max(
        1,
        min(
            int(worker_count),
            max(1, (os.cpu_count() or 4) // 2),
            _MAX_PROCESS_WORKERS,
        ),
    )


def _available_memory_mb() -> float | None:
    """Best-effort available system memory without requiring an extra runtime dependency."""
    try:
        if sys.platform == "win32":

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return float(status.ullAvailPhys) / (1024.0 * 1024.0)
        elif sys.platform.startswith("linux"):
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        return float(line.split()[1]) / 1024.0
            raise ValueError("MemAvailable not found")
        elif hasattr(os, "sysconf") and "SC_AVPHYS_PAGES" in os.sysconf_names:
            pages = float(os.sysconf("SC_AVPHYS_PAGES"))
            page_size = float(os.sysconf("SC_PAGE_SIZE"))
            return pages * page_size / (1024.0 * 1024.0)
    except Exception:
        return None
    return None


def _auto_tree_rss_budget_mb() -> float:
    profile = os.environ.get("QTRACKER_PERFORMANCE_PROFILE", "auto").strip().lower()
    if profile == "memory":
        return _AUTO_TREE_RSS_BUDGET_MB
    available = _available_memory_mb()
    if available is None or available <= 0:
        return _AUTO_TREE_RSS_BUDGET_MB
    # Use at most 35% of currently available RAM, bounded between the measured
    # conservative baseline and a 4 GB process-tree cap.
    return min(max(available * 0.35, _AUTO_TREE_RSS_BUDGET_MB), 4096.0)


def _auto_process_worker_cap(budget_mb: float | None = None) -> int:
    budget = _auto_tree_rss_budget_mb() if budget_mb is None else float(budget_mb)
    available = max(0.0, budget - _AUTO_PARENT_RESERVE_MB)
    return int(available // max(1.0, _AUTO_WORKER_RSS_ESTIMATE_MB))


def _should_use_process(
    execution: str,
    *,
    default_source_factory: bool,
    worker_count: int,
    chunk_count: int,
    total_frames: int,
    width: int,
    height: int,
    roi: ROI | None = None,
    platform_name: str | None = None,
) -> bool:
    """Decide process vs thread pool for the detection stage.

    Explicit ``execution="process"`` remains available on every platform.
    ``auto`` defaults to threads; process auto-selection is deliberately very
    conservative and disabled on Windows where spawn/import overhead dominates.
    """
    if not default_source_factory or worker_count <= 1:
        return False
    if execution == "process":
        return True
    if execution != "auto":
        return False
    if os.environ.get("QTRACKER_PERFORMANCE_PROFILE", "").strip().lower() == "memory":
        return False
    platform = sys.platform if platform_name is None else platform_name
    if platform == "win32":
        return False
    if chunk_count <= 1 or total_frames < _AUTO_PROCESS_MIN_FRAMES:
        return False
    planned_workers = _planned_process_workers(worker_count)
    if planned_workers < 2 or planned_workers > _auto_process_worker_cap():
        return False
    available_memory = _available_memory_mb()
    if available_memory is None:
        return False
    estimated_tree_mb = _AUTO_PARENT_RESERVE_MB + planned_workers * _AUTO_WORKER_RSS_ESTIMATE_MB
    if estimated_tree_mb > available_memory * 0.5:
        return False
    effective_area = max(1, int(roi.w) * int(roi.h)) if roi is not None else max(1, int(width)) * max(1, int(height))
    pixel_work = int(total_frames) * effective_area
    return pixel_work >= _AUTO_PROCESS_MIN_PIXELS


def default_worker_count() -> int:
    return max(1, min(os.cpu_count() or 4, 8))


def _plan_chunks_with_keyframes(
    start: int,
    end: int,
    target_size: int,
    keyframes: np.ndarray,
) -> list[tuple[int, int]] | None:
    kfs = np.asarray(keyframes, dtype=np.int64)
    kfs = kfs[(kfs > start) & (kfs < end)]
    if kfs.size == 0:
        return None
    max_size = max(128, int(target_size))
    chunks: list[tuple[int, int]] = []
    cur = start
    while cur < end:
        target_end = min(end, cur + max(1, int(target_size)))
        if target_end >= end:
            chunks.append((cur, end))
            break
        allowed = min(end, cur + max_size)
        lo = int(np.searchsorted(kfs, cur, side="right"))
        hi = int(np.searchsorted(kfs, allowed, side="right"))
        if lo < hi:
            pos = int(np.searchsorted(kfs, target_end))
            left = max(pos - 1, lo)
            right = min(pos, hi - 1)
            choice = left if abs(int(kfs[left]) - target_end) <= abs(int(kfs[right]) - target_end) else right
            cut = int(kfs[choice])
        else:
            cut = target_end
        if cut <= cur or cut >= end:
            cut = target_end if target_end > cur else end
        chunks.append((cur, cut))
        cur = cut
    return chunks


def plan_chunks(
    start: int,
    end: int,
    workers: int | None = None,
    *,
    keyframes: np.ndarray | None = None,
) -> list[tuple[int, int]]:
    """Split ``[start, end)`` into contiguous frame chunks for parallel detection.

    When sorted ``keyframes`` are supplied, internal chunk boundaries prefer
    the nearest keyframe within the bounded chunk-size window so workers can
    seek directly instead of decoding a full GOP of discarded frames. Chunk
    sizes stay bounded (<= max(128, base chunk size)).
    """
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
    if keyframes is not None and keyframes.size:
        target_size = max(b - a for a, b in chunks)
        aligned = _plan_chunks_with_keyframes(start, end, target_size, keyframes)
        if aligned:
            return aligned
    return chunks


def _check(task: TaskContext) -> None:
    check = getattr(task, "check_cancelled", None)
    if callable(check):
        check()
        return
    event = getattr(task, "cancel_event", None)
    if event is not None and event.is_set():
        raise OperationCancelled("任务已取消")


def _report(task: TaskContext, progress: float | None, message: str = "") -> None:
    report = getattr(task, "report", None)
    if callable(report):
        report(progress, message)


def _process_worker_init(
    source_path: str,
    detection_dict: dict,
    roi: ROI | None,
    index: VideoIndex | None,
    frame_pts: np.ndarray | None,
) -> None:
    """Initialize a process-pool worker once (libraries, pipeline, index)."""
    import cv2

    cv2.setNumThreads(1)
    pipeline = DetectionPipeline(DetectionParams.model_validate(detection_dict))
    _PROCESS_STATE.clear()
    _PROCESS_STATE.update(
        {
            "source_path": source_path,
            "source": None,
            "pipeline": pipeline,
            "roi": roi,
            "index": index,
            "frame_pts": frame_pts,
        }
    )

    def _close_source() -> None:
        source = _PROCESS_STATE.get("source")
        _PROCESS_STATE["source"] = None
        if source is not None:
            with contextlib.suppress(Exception):
                source.close()

    atexit.register(_close_source)


def _process_get_source() -> VideoSource:
    source = _PROCESS_STATE.get("source")
    if source is None:
        source = create_source(str(_PROCESS_STATE["source_path"]))
        _configure_source_index(
            source,
            _PROCESS_STATE.get("index"),  # type: ignore[arg-type]
            _PROCESS_STATE.get("frame_pts"),  # type: ignore[arg-type]
        )
        _PROCESS_STATE["source"] = source
    return source


def _detect_chunk_worker(chunk: tuple[int, int], cancel_proxy, progress_queue=None) -> list[tuple]:
    """Top-level process-pool worker for a frame chunk (spawn-safe)."""
    if not _PROCESS_STATE:
        raise RuntimeError("分析进程未初始化")
    pipeline: DetectionPipeline = _PROCESS_STATE["pipeline"]  # type: ignore[assignment]
    roi: ROI | None = _PROCESS_STATE.get("roi")  # type: ignore[assignment]
    source = _process_get_source()
    results: list[tuple] = []
    frames_done = 0
    for frame in source.frames(chunk[0], chunk[1], cancel=cancel_proxy):
        if cancel_proxy.is_set():
            raise OperationCancelled("视频检测已取消")
        detection = pipeline.detect(
            frame.analysis_image(),
            frame.index,
            roi=roi,
            normalized_gray=frame.normalized_gray,
        )
        frames_done += 1
        if progress_queue is not None and frames_done % 16 == 0:
            progress_queue.put(16)
        results.append(
            (
                int(detection.frame),
                detection.xs,
                detection.ys,
                detection.areas,
                detection.intensities,
                detection.confidences,
            )
        )
    if progress_queue is not None and frames_done % 16:
        progress_queue.put(frames_done % 16)
    return results


def _configure_source_index(
    source: VideoSource,
    index: VideoIndex | None,
    frame_pts: np.ndarray | None,
) -> None:
    if index is None:
        return
    setter = getattr(source, "set_precomputed_index", None)
    if not callable(setter):
        return
    try:
        setter(index, frame_pts)
    except Exception:
        logger.warning("应用预构建视频索引失败，源将自行建立索引", exc_info=True)


def _run_process_detection(
    task: TaskContext,
    *,
    source_path: str,
    params: AnalysisParams,
    chunks: list[tuple[int, int]],
    process_workers: int,
    prebuilt_index: VideoIndex | None,
    prebuilt_frame_pts: np.ndarray | None,
) -> list[DetectionFrame]:
    """Run parallel chunk detection in a bounded persistent process pool."""
    total_frames = sum(b - a for a, b in chunks)
    progress_lock = threading.Lock()
    done_frames = 0
    detections: list[DetectionFrame] = []
    pending: deque[tuple[tuple[int, int], object]] = deque()
    next_idx = 0
    in_flight_limit = max(1, process_workers * _MAX_INFLIGHT_FACTOR)

    mp_context = multiprocessing.get_context("spawn")
    manager = None
    cancel_proxy = None
    stop_watch = threading.Event()
    watcher = None
    executor = None
    try:
        manager = mp_context.Manager()
        cancel_proxy = manager.Event()
        progress_queue = manager.Queue()
        parent_cancel = getattr(task, "cancel_event", None)

        def watch_cancel() -> None:
            while not stop_watch.is_set():
                if parent_cancel is not None and parent_cancel.is_set():
                    with contextlib.suppress(Exception):
                        cancel_proxy.set()
                    return
                stop_watch.wait(0.02)

        watcher = threading.Thread(target=watch_cancel, name="qtracker-cancel-watch", daemon=True)
        watcher.start()
        detection_dict = params.detection.model_dump(mode="json")
        executor = ProcessPoolExecutor(
            max_workers=process_workers,
            mp_context=mp_context,
            initializer=_process_worker_init,
            initargs=(
                str(Path(source_path)),
                detection_dict,
                params.roi,
                prebuilt_index,
                prebuilt_frame_pts,
            ),
        )

        def submit_next() -> None:
            nonlocal next_idx
            while next_idx < len(chunks) and len(pending) < in_flight_limit:
                chunk = chunks[next_idx]
                future = executor.submit(_detect_chunk_worker, chunk, cancel_proxy, progress_queue)
                pending.append((chunk, future))
                next_idx += 1

        def drain_progress() -> None:
            nonlocal done_frames
            if progress_queue is None:
                return
            while progress_queue is not None:
                try:
                    amount = int(progress_queue.get_nowait())
                except queue.Empty:
                    break
                with progress_lock:
                    done_frames = min(total_frames, done_frames + max(1, amount))
                    _report(task, 0.9 * done_frames / max(1, total_frames), "检测中")

        submit_next()
        while pending:
            _check(task)
            drain_progress()
            future = pending[0][1]
            if not future.done():
                try:
                    future.result(timeout=0.05)
                except TimeoutError:
                    continue
            pending.popleft()
            raw_results = future.result()
            for item in raw_results:
                if len(item) == 6:
                    frame_id, xs, ys, areas, intensities, confidences = item
                else:
                    frame_id, xs, ys, areas, intensities = item
                    confidences = None
                detections.append(
                    DetectionFrame(
                        frame=frame_id,
                        xs=xs,
                        ys=ys,
                        areas=areas,
                        intensities=intensities,
                        confidences=confidences,
                    )
                )
            submit_next()
            _check(task)
        drain_progress()
        return detections
    except BaseException:
        if cancel_proxy is not None:
            with contextlib.suppress(Exception):
                cancel_proxy.set()
        for _, future in pending:
            with contextlib.suppress(Exception):
                future.cancel()
        raise
    finally:
        stop_watch.set()
        if watcher is not None:
            watcher.join(timeout=0.5)
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        if manager is not None:
            with contextlib.suppress(Exception):
                manager.shutdown()


def _run_thread_detection(
    task: TaskContext,
    *,
    source_path: str | Path,
    params: AnalysisParams,
    chunks: list[tuple[int, int]],
    worker_count: int,
    source_factory: SourceFactory,
    cancel_event: threading.Event | None,
    prebuilt_index: VideoIndex | None,
    prebuilt_frame_pts: np.ndarray | None,
) -> list[DetectionFrame]:
    total_frames = sum(b - a for a, b in chunks)
    progress_lock = threading.Lock()
    done_frames = 0
    detections: list[DetectionFrame] = []
    pending: deque[tuple[tuple[int, int], object]] = deque()
    next_idx = 0
    in_flight_limit = max(1, worker_count * _MAX_INFLIGHT_FACTOR)

    def detect_chunk(chunk: tuple[int, int]) -> list[DetectionFrame]:
        nonlocal done_frames
        pipeline = DetectionPipeline(params.detection)
        source = source_factory(source_path)
        _configure_source_index(source, prebuilt_index, prebuilt_frame_pts)
        results: list[DetectionFrame] = []
        try:
            for frame in source.frames(chunk[0], chunk[1], cancel=cancel_event):
                _check(task)
                detection = pipeline.detect(
                    frame.analysis_image(),
                    frame.index,
                    roi=params.roi,
                    normalized_gray=frame.normalized_gray,
                )
                results.append(detection)
                with progress_lock:
                    done_frames += 1
                    _report(task, 0.9 * done_frames / max(1, total_frames), "检测中")
        finally:
            source.close()
        return results

    executor = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="qtracker-detect")

    def submit_next() -> None:
        nonlocal next_idx
        while next_idx < len(chunks) and len(pending) < in_flight_limit:
            chunk = chunks[next_idx]
            future = executor.submit(detect_chunk, chunk)
            pending.append((chunk, future))
            next_idx += 1

    try:
        submit_next()
        while pending:
            _check(task)
            _, future = pending.popleft()
            detections.extend(future.result())
            submit_next()
            _check(task)
        return detections
    except BaseException:
        if cancel_event is not None:
            cancel_event.set()
        for _, future in pending:
            with contextlib.suppress(Exception):
                future.cancel()
        raise
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def run_analysis(
    task: TaskContext,
    *,
    source_path: str | Path,
    params: AnalysisParams,
    source_factory: SourceFactory = create_source,
    workers: int | None = None,
    execution: str = "auto",
) -> TrackSet:
    """Run detection and tracking over the requested frame range.

    ``execution`` is ``"auto"`` (threads for short/small workloads; a
    memory-budgeted persistent process pool only for large pixel-heavy batches
    on hosts where >=2 workers fit the 672.3 MB reference RSS budget),
    ``"thread"``, or ``"process"`` (explicit override; logs when its estimated
    peak RSS exceeds the reference budget). Custom ``source_factory`` always
    uses threads (factories are not spawn-picklable).
    """
    if not isinstance(params, AnalysisParams):
        raise CoreValidationError("run_analysis 需要 AnalysisParams")
    if execution not in ("auto", "thread", "process"):
        raise CoreValidationError(f"无效的 execution 参数: {execution!r}")
    params = params.model_copy(deep=True)
    cancel_event = getattr(task, "cancel_event", None)

    # Probe metadata and resolve exact frame range. Build the seek index at
    # most once in the parent when chunked/offset work needs it, then share it
    # with workers so they never re-demux the whole file per chunk.
    prebuilt_index: VideoIndex | None = None
    prebuilt_frame_pts: np.ndarray | None = None
    chunks: list[tuple[int, int]] = []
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
                raise CoreValidationError(f"帧范围 [{frame_range.start}, {frame_range.end}) 超出视频总帧数 {total}")
            start, end = frame_range.start, frame_range.end
        if params.roi is not None and (
            params.roi.x < 0 or params.roi.y < 0 or params.roi.x1 > meta.width or params.roi.y1 > meta.height
        ):
            raise CoreValidationError(f"分析 ROI {params.roi.to_list()} 超出视频画面 {meta.width}x{meta.height}")
        if end > start and source_factory is create_source:
            planned = plan_chunks(start, end, workers)
            needs_index = start > 0 or len(planned) > 1
            if probe.index is None and needs_index:
                _check(task)
                _report(task, 0.0, "读取视频索引")
                probe.ensure_index(cancel=cancel_event)
            if probe.index is not None:
                prebuilt_index = probe.index
                prebuilt_frame_pts = getattr(probe, "frame_pts", None)
                chunks = plan_chunks(start, end, workers, keyframes=prebuilt_index.keyframes)
            else:
                chunks = planned
        elif end > start:
            chunks = plan_chunks(start, end, workers)
    finally:
        probe.close()

    total_frames = end - start
    if total_frames <= 0:
        raise CoreValidationError("分析帧范围为空")

    _check(task)
    _report(task, 0.0, "检测中")
    if not chunks:
        chunks = plan_chunks(start, end, workers)
    if not chunks:
        raise CoreValidationError("无法生成检测分块")
    worker_base = default_worker_count() if workers is None else max(1, int(workers))
    worker_count = max(1, min(worker_base, len(chunks)))
    default_source_factory = source_factory is create_source
    use_process = _should_use_process(
        execution,
        default_source_factory=default_source_factory,
        worker_count=worker_count,
        chunk_count=len(chunks),
        total_frames=total_frames,
        width=meta.width,
        height=meta.height,
        roi=params.roi,
    )

    mode_name = "process" if use_process else "thread"
    planned = _planned_process_workers(worker_count) if use_process else worker_count
    estimated_mb = _AUTO_PARENT_RESERVE_MB + planned * _AUTO_WORKER_RSS_ESTIMATE_MB if use_process else 0.0
    logger.info(
        "分析执行模式=%s execution=%s workers=%d frames=%d effective_size=%sx%s estimated_tree_mb=%.0f",
        mode_name,
        execution,
        planned,
        total_frames,
        meta.width,
        meta.height,
        estimated_mb,
    )
    detections: list[DetectionFrame] = []
    if use_process:
        worker_count = max(1, min(worker_count, len(chunks)))
        process_workers = _planned_process_workers(worker_count)
        estimated_tree_mb = _AUTO_PARENT_RESERVE_MB + process_workers * _AUTO_WORKER_RSS_ESTIMATE_MB
        runtime_budget_mb = _auto_tree_rss_budget_mb()
        if estimated_tree_mb > runtime_budget_mb:
            logger.warning(
                "进程池预计峰值内存 %.0f MB 超过参考预算 %.1f MB（process_workers=%d）",
                estimated_tree_mb,
                runtime_budget_mb,
                process_workers,
            )
        try:
            detections = _run_process_detection(
                task,
                source_path=str(Path(source_path)),
                params=params,
                chunks=chunks,
                process_workers=process_workers,
                prebuilt_index=prebuilt_index,
                prebuilt_frame_pts=prebuilt_frame_pts,
            )
        except (OperationCancelled, CoreValidationError):
            raise
        except Exception:
            if execution != "auto":
                raise
            logger.warning("自动进程池检测失败，回退到线程模式", exc_info=True)
            _check(task)
            _report(task, 0.0, "检测中")
            use_process = False
    if not use_process:
        detections = _run_thread_detection(
            task,
            source_path=source_path,
            params=params,
            chunks=chunks,
            worker_count=worker_count,
            source_factory=source_factory,
            cancel_event=cancel_event,
            prebuilt_index=prebuilt_index,
            prebuilt_frame_pts=prebuilt_frame_pts,
        )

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
    task: TaskContext,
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
            raise FrameOutOfRangeError(f"帧号超出视频范围: {frame_index} >= {source.meta.frame_count}")
        frame = source.read_frame(frame_index)
    finally:
        source.close()
    _check(task)
    pipeline = DetectionPipeline(params.detection)
    if include_mask:
        preview = pipeline.preview(
            frame.analysis_image(),
            frame_index,
            roi=params.roi,
            normalized_gray=frame.normalized_gray,
        )
    else:
        started = time.perf_counter()
        detection = pipeline.detect(
            frame.analysis_image(),
            frame_index,
            roi=params.roi,
            normalized_gray=frame.normalized_gray,
        )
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


def sample_autotune_indices(current_frame: int, frame_count: int, max_frames: int = 3) -> list[int]:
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
    task: TaskContext,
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
        range_spec = base_params.frame_range if base_params is not None else None
        range_start = range_spec.start if range_spec is not None else 0
        range_end = range_spec.end if range_spec is not None else total
        range_start = max(0, min(range_start, total - 1))
        range_end = max(range_start + 1, min(range_end, total))
        if samples:
            sample_frame = int(frame_indices[0]) if frame_indices else range_start
            if not (0 <= sample_frame < total):
                raise CoreValidationError(f"样本所在帧 {sample_frame} 超出视频总帧数 {total}")
            chosen = [sample_frame]
        elif frame_indices:
            chosen = [
                max(range_start, min(int(i), range_end - 1)) for i in frame_indices if range_start <= int(i) < range_end
            ] or [range_start]
        else:
            offsets = sample_autotune_indices(0, range_end - range_start, max_frames=3)
            chosen = [range_start + offset for offset in offsets]
        # Deduplicate preserving order
        unique_indices: list[int] = []
        for idx in chosen:
            if idx not in unique_indices:
                unique_indices.append(idx)
        for pos, idx in enumerate(unique_indices):
            _check(task)
            if samples:
                frame = source.read_frame(idx)
                frames_rgb.append(frame.analysis_image())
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
                frames_rgb.append(got.analysis_image())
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
