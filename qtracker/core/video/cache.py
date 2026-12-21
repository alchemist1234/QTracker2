"""Frame cache with byte-budgeted LRU eviction."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CacheStats:
    hits: int
    misses: int
    entries: int
    bytes: int
    evictions: int


class FrameCache:
    """Thread-safe byte-budgeted LRU cache for decoded frame arrays."""

    def __init__(self, max_bytes: int = 384 * 1024 * 1024):
        if max_bytes < 0:
            raise ValueError(f"max_bytes 不能为负: {max_bytes}")
        self._lock = threading.RLock()
        self._max_bytes = int(max_bytes)
        self._entries: "OrderedDict[int, np.ndarray]" = OrderedDict()
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(self, frame_index: int) -> np.ndarray | None:
        frame_index = int(frame_index)
        with self._lock:
            frame = self._entries.get(frame_index)
            if frame is None:
                self._misses += 1
                return None
            self._entries.move_to_end(frame_index)
            self._hits += 1
            return frame

    def put(self, frame_index: int, frame: np.ndarray) -> bool:
        frame_index = int(frame_index)
        if not isinstance(frame, np.ndarray):
            raise TypeError("FrameCache.put 需要 numpy.ndarray")
        nbytes = int(frame.nbytes)
        with self._lock:
            if nbytes > self._max_bytes:
                return False
            if frame.flags.writeable:
                frame.setflags(write=False)
            existing = self._entries.pop(frame_index, None)
            if existing is not None:
                self._bytes -= int(existing.nbytes)
            self._entries[frame_index] = frame
            self._entries.move_to_end(frame_index)
            self._bytes += nbytes
            while self._bytes > self._max_bytes and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self._bytes -= int(evicted.nbytes)
                self._evictions += 1
            return True

    def contains(self, frame_index: int) -> bool:
        with self._lock:
            return int(frame_index) in self._entries

    def invalidate(self, frame_index: int | None = None) -> None:
        with self._lock:
            if frame_index is None:
                self._entries.clear()
                self._bytes = 0
                return
            frame_index = int(frame_index)
            existing = self._entries.pop(frame_index, None)
            if existing is not None:
                self._bytes -= int(existing.nbytes)

    def set_budget(self, max_bytes: int) -> None:
        if max_bytes < 0:
            raise ValueError(f"max_bytes 不能为负: {max_bytes}")
        with self._lock:
            self._max_bytes = int(max_bytes)
            while self._bytes > self._max_bytes and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self._bytes -= int(evicted.nbytes)
                self._evictions += 1

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                entries=len(self._entries),
                bytes=self._bytes,
                evictions=self._evictions,
            )
