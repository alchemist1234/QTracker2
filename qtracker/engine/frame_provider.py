"""Single-worker frame decoding provider with bounded cache and prefetch."""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal

from qtracker.core.models import FrameRange, VideoMeta
from qtracker.core.video.cache import CompressedFrameCache, FrameCache
from qtracker.core.video.source import Frame, VideoIndex, VideoSource, create_source

logger = logging.getLogger(__name__)

SourceFactory = Callable[[str | Path], VideoSource]
_MAX_PREFETCH = 32
_RAW_CACHE_MIN_BYTES = 16 * 1024 * 1024
_RAW_CACHE_MAX_BYTES = 96 * 1024 * 1024


def _split_cache_budget(cache_mb: int) -> tuple[int, int]:
    total = max(1, int(cache_mb)) * 1024 * 1024
    raw_target = min(_RAW_CACHE_MAX_BYTES, max(_RAW_CACHE_MIN_BYTES, total // 4))
    raw_bytes = min(raw_target, max(1, total // 2)) if total < 64 * 1024 * 1024 else raw_target
    return raw_bytes, max(0, total - raw_bytes)


class FrameProvider(QObject):
    """Owns a dedicated decode thread and LRU cache; requests are latest-wins for urgent frames."""

    sig_frame_ready = Signal(int, int, object)  # frame_index, generation, ndarray
    sig_frame_failed = Signal(int, int, str)  # frame_index, generation, message
    sig_meta_updated = Signal(object, object)  # VideoMeta, VideoIndex
    sig_meta_indexed = Signal(object, object)  # VideoMeta, VideoIndex (alias)
    sig_source_changed = Signal(int)  # generation

    def __init__(
        self,
        cache: FrameCache | None = None,
        cache_mb: int = 512,
        source_factory: SourceFactory = create_source,
        task_manager=None,
        parent: QObject | None = None,
        compressed_codec: str = "zstd",
    ):
        super().__init__(parent)
        self._cache_mb = int(cache_mb)
        self._custom_cache = cache is not None
        raw_budget, compressed_budget = _split_cache_budget(self._cache_mb)
        self._cache = cache if cache is not None else FrameCache(raw_budget)
        if cache is not None:
            compressed_budget = max(0, self._cache_mb * 1024 * 1024 - self._cache.max_bytes)
        self._compressed_cache = CompressedFrameCache(compressed_budget, codec=compressed_codec)
        self._source_factory = source_factory
        self._task_manager = task_manager
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._generation = 0
        self._path: Path | None = None
        self._meta: VideoMeta | None = None
        self._index: VideoIndex | None = None
        self._index_task_id: str | None = None
        self._index_fallback_thread: threading.Thread | None = None
        self._fallback_cancel: threading.Event | None = None
        self._urgent: tuple[int, int] | None = None
        self._prefetch: list[tuple[int, int]] = []
        self._loop_range: FrameRange | None = None
        self._warm_thread: threading.Thread | None = None
        self._warm_cancel: threading.Event | None = None
        self._warm_token = 0
        self._warm_generation = -1
        self._warm_complete_key: tuple[int, int, int] | None = None
        self._warm_blocked_key: tuple[int, int, int] | None = None
        self._warm_write_lock = threading.Lock()
        self._discard_source = False
        self._stop = False
        self._worker_source: VideoSource | None = None
        self._worker_source_generation = -1
        self._worker_thread = threading.Thread(target=self._worker_loop, name="qtracker-frame-decoder", daemon=True)
        self._worker_thread.start()

    # ----- properties ----------------------------------------------------
    @property
    def meta(self) -> VideoMeta | None:
        with self._lock:
            return self._meta

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def index(self) -> VideoIndex | None:
        with self._lock:
            return self._index

    @property
    def source_path(self) -> Path | None:
        with self._lock:
            return self._path

    @property
    def cache(self) -> FrameCache:
        return self._cache

    @property
    def compressed_cache(self) -> CompressedFrameCache:
        return self._compressed_cache

    @property
    def loop_range(self) -> FrameRange | None:
        with self._lock:
            return self._loop_range

    def get_cached(self, frame_index: int) -> np.ndarray | None:
        return self._cache.get(int(frame_index))

    def set_cache_budget(self, cache_mb: int) -> None:
        mb = int(cache_mb)
        if mb < 1:
            raise ValueError(f"缓存预算必须 >=1 MB: {cache_mb}")
        raw_budget, compressed_budget = _split_cache_budget(mb)
        self._cache_mb = mb
        if not self._custom_cache:
            self._cache.set_budget(raw_budget)
        else:
            compressed_budget = max(0, mb * 1024 * 1024 - self._cache.max_bytes)
        self._compressed_cache.set_budget(compressed_budget)
        with self._condition:
            self._warm_complete_key = None
            self._warm_blocked_key = None

    @property
    def cache_budget_mb(self) -> int:
        return self._cache_mb

    def _cancel_warm_thread(self) -> None:
        with self._condition:
            self._warm_token += 1
            self._loop_range = None
            self._warm_generation = -1
            self._warm_complete_key = None
            self._warm_blocked_key = None
            cancel = self._warm_cancel
            self._warm_cancel = None
            self._warm_thread = None
        if cancel is not None:
            cancel.set()

    def clear(self) -> None:
        """Drop the current source/decoded frames and cancel its index task."""
        self._cancel_warm_thread()
        with self._condition:
            self._generation += 1
            generation = self._generation
            old_index_task = self._index_task_id
            self._index_task_id = None
            self._path = None
            self._meta = None
            self._index = None
            self._urgent = None
            self._prefetch.clear()
            self._discard_source = True
            self._cache.invalidate()
            self._compressed_cache.invalidate()
            self._condition.notify_all()
            deadline = time.monotonic() + 0.5
            while self._worker_source is not None and time.monotonic() < deadline:
                self._condition.wait(0.02)
        with self._warm_write_lock:
            self._compressed_cache.invalidate()
        if old_index_task is not None and self._task_manager is not None:
            with contextlib.suppress(Exception):
                self._task_manager.cancel(old_index_task)
        self._cancel_fallback_index()
        self.sig_source_changed.emit(generation)

    # ----- source / index ------------------------------------------------
    def open_source(self, path: str | Path) -> VideoMeta:
        """Open a new video source; increments generation and clears frame cache."""
        path = Path(path)
        probe = self._source_factory(path)
        try:
            meta = probe.meta
        finally:
            probe.close()

        self._cancel_warm_thread()
        with self._condition:
            self._generation += 1
            generation = self._generation
            old_index_task = self._index_task_id
            self._index_task_id = None
            self._path = path
            self._meta = meta
            self._index = None
            self._urgent = None
            self._prefetch.clear()
            self._discard_source = True
            self._cache.invalidate()
            self._compressed_cache.invalidate()
            self._condition.notify_all()
        with self._warm_write_lock:
            self._compressed_cache.invalidate()

        if old_index_task is not None and self._task_manager is not None:
            with contextlib.suppress(Exception):
                self._task_manager.cancel(old_index_task)
        self._cancel_fallback_index()
        self.sig_source_changed.emit(generation)
        self._submit_index_task(path, generation)
        return meta

    def _submit_index_task(self, path: Path, generation: int) -> None:
        if self._task_manager is not None:
            try:
                task_id = self._task_manager.submit(
                    "index",
                    self.tr("读取视频信息"),
                    lambda ctx: self._run_index_task(ctx, path),
                    on_success=lambda result, gen=generation: self._on_index_success(gen, result),
                )
                with self._condition:
                    if generation == self._generation:
                        self._index_task_id = task_id
                if generation != self._generation:
                    self._task_manager.cancel(task_id)
            except Exception:
                logger.exception("提交视频索引任务失败")
                self._start_fallback_index(path, generation)
        else:
            self._start_fallback_index(path, generation)

    def _run_index_task(self, ctx, path: Path):
        source = self._source_factory(path)
        try:

            def progress(done: int, total: int) -> None:
                if total and total > 0:
                    ctx.report(done / total, "读取视频索引")
                else:
                    ctx.report(None, "读取视频索引")

            index = source.ensure_index(cancel=ctx.cancel_event, progress=progress)
            return source.meta, index
        finally:
            source.close()

    def _start_fallback_index(self, path: Path, generation: int) -> None:
        cancel_event = threading.Event()
        with self._condition:
            self._fallback_cancel = cancel_event

        def run() -> None:
            source = None
            try:
                source = self._source_factory(path)
                index = source.ensure_index(cancel=cancel_event)
                if cancel_event.is_set():
                    return
                meta = source.meta
                self._on_index_success(generation, (meta, index))
            except Exception as exc:
                logger.debug("后台索引构建失败或已取消: %s", exc)
            finally:
                if source is not None:
                    source.close()
                with self._condition:
                    if self._fallback_cancel is cancel_event:
                        self._fallback_cancel = None

        thread = threading.Thread(target=run, name="qtracker-index", daemon=True)
        with self._condition:
            self._index_fallback_thread = thread
        thread.start()

    def _cancel_fallback_index(self) -> None:
        with self._condition:
            event = self._fallback_cancel
            thread = self._index_fallback_thread
            if event is not None:
                event.set()
            self._index_fallback_thread = None
            self._fallback_cancel = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _on_index_success(self, generation: int, result) -> None:
        meta, index = result
        with self._condition:
            if generation != self._generation or self._stop:
                return
            self._meta = replace(meta, frame_count=index.frame_count, is_vfr=index.is_vfr)
            self._index = index
            self._index_task_id = None
            new_meta = self._meta
        self.sig_meta_updated.emit(new_meta, index)
        self.sig_meta_indexed.emit(new_meta, index)

    # ----- frame requests ------------------------------------------------
    def _validate_index(self, index: int, meta: VideoMeta | None) -> str | None:
        if isinstance(index, bool) or not isinstance(index, int):
            return f"帧号必须为整数: {index!r}"
        if index < 0:
            return f"帧号不能为负: {index}"
        if meta is not None and meta.frame_count is not None and index >= meta.frame_count:
            return f"帧号超出视频范围: {index} >= {meta.frame_count}"
        return None

    def request_frame(self, index: int, *, urgent: bool = True) -> None:
        with self._lock:
            generation = self._generation
            meta = self._meta
            path = self._path
        error = self._validate_index(index, meta)
        if error is not None:
            self.sig_frame_failed.emit(index if isinstance(index, int) else -1, generation, error)
            return
        index = int(index)
        if path is None or meta is None:
            self.sig_frame_failed.emit(index, generation, "尚未打开视频源")
            return
        cached = self._cache.get(index)
        if cached is not None:
            self.sig_frame_ready.emit(index, generation, cached)
            return
        with self._condition:
            if generation != self._generation or self._stop:
                return
            if urgent:
                self._urgent = (index, generation)
            else:
                self._add_prefetch_locked([(index, generation)])
            self._condition.notify_all()

    def _add_prefetch_locked(self, items: Sequence[tuple[int, int]]) -> None:
        existing = {idx for idx, _ in self._prefetch}
        if self._urgent is not None:
            existing.add(self._urgent[0])
        for idx, generation in items:
            if generation != self._generation:
                continue
            if idx in existing:
                continue
            if self._cache.contains(idx):
                continue
            self._prefetch.append((idx, generation))
            existing.add(idx)
        if len(self._prefetch) > _MAX_PREFETCH:
            del self._prefetch[_MAX_PREFETCH:]

    def prefetch(self, frame_indices: Iterable[int]) -> None:
        items: list[tuple[int, int]] = []
        with self._lock:
            generation = self._generation
            meta = self._meta
        if meta is None:
            return
        for index in frame_indices:
            if isinstance(index, bool) or not isinstance(index, (int, np.integer)):
                continue
            index = int(index)
            if index < 0:
                continue
            if meta.frame_count is not None and index >= meta.frame_count:
                continue
            if self._cache.contains(index):
                continue
            items.append((index, generation))
        if not items:
            return
        with self._condition:
            if generation != self._generation or self._stop:
                return
            self._add_prefetch_locked(items)
            self._condition.notify_all()

    def clear_prefetch(self) -> None:
        with self._condition:
            self._prefetch.clear()
            self._condition.notify_all()

    def set_loop_range(self, frame_range: FrameRange | None) -> None:
        """Warm the compressed cache for the active loop range in the background."""
        if frame_range is not None and not isinstance(frame_range, FrameRange):
            raise ValueError("loop range 必须是 FrameRange 或 None")
        thread_to_start: threading.Thread | None = None
        with self._condition:
            if self._stop:
                return
            generation = self._generation
            path = self._path
            meta = self._meta
            normalized = frame_range
            if normalized is not None and meta is not None and meta.frame_count:
                count = int(meta.frame_count)
                start = max(0, min(normalized.start, count))
                end = max(0, min(normalized.end, count))
                normalized = FrameRange(start, end) if end > start else None
            key = (generation, normalized.start, normalized.end) if normalized is not None else None
            active = self._warm_thread is not None and self._warm_thread.is_alive()
            cached_key = self._warm_complete_key == key or self._warm_blocked_key == key
            if (
                normalized == self._loop_range
                and generation == self._warm_generation
                and (normalized is None or active or (key is not None and cached_key))
            ):
                return
            all_cached = False
            if normalized is not None and meta is not None and meta.frame_count is not None:
                if key is not None and self._warm_complete_key == key:
                    all_cached = True
                elif self._compressed_cache.stats().entries >= normalized.count:
                    all_cached = all(
                        self._compressed_cache.contains(i) for i in range(normalized.start, normalized.end)
                    )
            self._warm_token += 1
            token = self._warm_token
            old_cancel = self._warm_cancel
            self._warm_cancel = None
            self._warm_thread = None
            self._loop_range = normalized
            self._warm_generation = generation
            self._warm_complete_key = key if all_cached else None
            self._warm_blocked_key = None
            if old_cancel is not None:
                old_cancel.set()
            if normalized is None or path is None or meta is None or all_cached:
                return
            cancel_event = threading.Event()
            thread = threading.Thread(
                target=self._warm_loop,
                args=(path, normalized, generation, token, cancel_event),
                name="qtracker-frame-cache",
                daemon=True,
            )
            self._warm_cancel = cancel_event
            self._warm_thread = thread
            thread_to_start = thread
        if thread_to_start is not None:
            thread_to_start.start()

    def _warm_loop(
        self,
        path: Path,
        frame_range: FrameRange,
        generation: int,
        token: int,
        cancel_event: threading.Event,
    ) -> None:
        source: VideoSource | None = None
        key = (generation, frame_range.start, frame_range.end)
        complete = False
        blocked = False
        first_written: int | None = None
        try:
            source = self._source_factory(path)
            for frame in source.frames(frame_range.start, frame_range.end, cancel=cancel_event):
                if cancel_event.is_set() or self._stop:
                    break
                index = int(frame.index)
                with self._warm_write_lock:
                    with self._condition:
                        if generation != self._generation or token != self._warm_token or self._stop:
                            break
                    if self._compressed_cache.contains(index):
                        continue
                    stored = self._compressed_cache.put(index, frame.rgb)
                if not stored:
                    blocked = True
                    break
                if first_written is None:
                    first_written = index
                elif not self._compressed_cache.contains(first_written):
                    blocked = True
                    break
                with self._condition:
                    if generation != self._generation or token != self._warm_token or self._stop:
                        self._compressed_cache.invalidate(index)
                        break
            else:
                complete = True
        except Exception as exc:
            if not cancel_event.is_set():
                logger.debug("循环范围帧缓存预热中止: %s", exc)
        finally:
            if source is not None:
                with contextlib.suppress(Exception):
                    source.close()
            with self._condition:
                if token == self._warm_token:
                    self._warm_cancel = None
                    self._warm_thread = None
                    if complete:
                        self._warm_complete_key = key
                    elif blocked:
                        self._warm_blocked_key = key

    # ----- decode worker -------------------------------------------------
    def _close_worker_source(self) -> None:
        if self._worker_source is not None:
            with contextlib.suppress(Exception):
                self._worker_source.close()
        self._worker_source = None
        self._worker_source_generation = -1

    def _decode_frame(self, index: int, generation: int) -> Frame:
        with self._lock:
            if generation != self._generation:
                raise RuntimeError("视频源已切换")
            path = self._path
        if path is None:
            raise RuntimeError("尚未打开视频源")
        if self._worker_source is None or self._worker_source_generation != generation:
            self._close_worker_source()
            self._worker_source = self._source_factory(path)
            self._worker_source_generation = generation
        return self._worker_source.read_frame(index)

    def _worker_loop(self) -> None:
        try:
            while True:
                action = None
                with self._condition:
                    while not self._stop and not self._discard_source and self._urgent is None and not self._prefetch:
                        self._condition.wait()
                    if self._stop:
                        break
                    if self._discard_source:
                        self._discard_source = False
                        self._close_worker_source()
                        self._condition.notify_all()
                        continue
                    if self._urgent is not None:
                        index, generation = self._urgent
                        self._urgent = None
                        action = ("urgent", index, generation)
                    elif self._prefetch:
                        index, generation = self._prefetch.pop(0)
                        action = ("prefetch", index, generation)
                if action is None:
                    continue
                kind, index, generation = action
                if generation != self._load_generation_safe():
                    continue
                cached = self._cache.get(index)
                if cached is not None:
                    if kind == "urgent":
                        self.sig_frame_ready.emit(index, generation, cached)
                    continue
                try:
                    compressed = self._compressed_cache.get(index)
                except Exception as exc:
                    logger.warning("读取压缩帧缓存 %s 失败: %s", index, exc)
                    self._compressed_cache.invalidate(index)
                    compressed = None
                if compressed is not None:
                    if generation != self._load_generation_safe():
                        continue
                    with self._condition:
                        if generation != self._generation or self._stop:
                            continue
                        self._cache.put(index, compressed)
                    if kind == "urgent":
                        self.sig_frame_ready.emit(index, generation, compressed)
                    continue
                try:
                    frame = self._decode_frame(index, generation)
                except Exception as exc:
                    logger.warning("解码帧 %s 失败: %s", index, exc)
                    if kind == "urgent" and generation == self._load_generation_safe() and not self._stop:
                        self.sig_frame_failed.emit(index, generation, str(exc))
                    continue
                with self._condition:
                    if generation != self._generation or self._stop:
                        continue
                    self._cache.put(index, frame.rgb)
                if kind == "urgent":
                    self.sig_frame_ready.emit(index, generation, frame.rgb)
        finally:
            self._close_worker_source()

    def _load_generation_safe(self) -> int:
        with self._lock:
            return self._generation

    def shutdown(self) -> None:
        """Stop the decode thread and cancel any pending index task."""
        warm_thread = self._warm_thread
        self._cancel_warm_thread()
        with self._condition:
            self._stop = True
            self._urgent = None
            self._prefetch.clear()
            index_task = self._index_task_id
            self._index_task_id = None
            self._condition.notify_all()
        if index_task is not None and self._task_manager is not None:
            with contextlib.suppress(Exception):
                self._task_manager.cancel(index_task)
        self._cancel_fallback_index()
        self._worker_thread.join(timeout=2.0)
        if warm_thread is not None and warm_thread is not threading.current_thread():
            warm_thread.join(timeout=1.0)
        if self._worker_thread.is_alive():
            logger.warning("等待帧解码线程退出超时（2000ms）")
        with self._warm_write_lock:
            self._cache.invalidate()
            self._compressed_cache.invalidate()
