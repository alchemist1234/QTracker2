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


@dataclass(frozen=True)
class CompressedCacheStats:
    hits: int
    misses: int
    entries: int
    bytes: int
    raw_bytes: int
    evictions: int
    codec: str


class FrameCache:
    """Thread-safe byte-budgeted LRU cache for decoded frame arrays."""

    def __init__(self, max_bytes: int = 384 * 1024 * 1024):
        if max_bytes < 0:
            raise ValueError(f"max_bytes 不能为负: {max_bytes}")
        self._lock = threading.RLock()
        self._max_bytes = int(max_bytes)
        self._entries: OrderedDict[int, np.ndarray] = OrderedDict()
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @property
    def max_bytes(self) -> int:
        with self._lock:
            return self._max_bytes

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


@dataclass(frozen=True)
class _CompressedEntry:
    shape: tuple[int, ...]
    dtype: str
    codec: str
    payload: bytes
    raw_bytes: int


def _encode_compressed(codec: str, array: np.ndarray, raw: bytes) -> tuple[str, bytes]:
    if codec == "raw":
        return "raw", raw
    import imagecodecs

    if codec == "zstd":
        payload = bytes(imagecodecs.zstd_encode(array))
    elif codec == "lz4":
        payload = bytes(imagecodecs.lz4_encode(array))
    else:
        raise ValueError(f"不支持的帧压缩编码: {codec!r}")
    if len(payload) >= len(raw):
        return "raw", raw
    return codec, payload


def _decode_compressed(entry: _CompressedEntry) -> bytes:
    if entry.codec == "raw":
        return entry.payload
    import imagecodecs

    if entry.codec == "zstd":
        return bytes(imagecodecs.zstd_decode(entry.payload))
    if entry.codec == "lz4":
        return bytes(imagecodecs.lz4_decode(entry.payload))
    raise ValueError(f"不支持的帧压缩编码: {entry.codec!r}")


class CompressedFrameCache:
    """Thread-safe byte-budgeted LRU cache storing lossless compressed frames."""

    def __init__(self, max_bytes: int = 384 * 1024 * 1024, *, codec: str = "zstd"):
        if max_bytes < 0:
            raise ValueError(f"压缩帧缓存预算不能为负: {max_bytes}")
        if codec not in ("zstd", "lz4"):
            raise ValueError(f"不支持的帧压缩编码: {codec!r}")
        self._lock = threading.RLock()
        self._max_bytes = int(max_bytes)
        self._codec = codec
        self._entries: OrderedDict[int, _CompressedEntry] = OrderedDict()
        self._bytes = 0
        self._raw_bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @property
    def max_bytes(self) -> int:
        with self._lock:
            return self._max_bytes

    @property
    def codec(self) -> str:
        return self._codec

    def get(self, frame_index: int) -> np.ndarray | None:
        frame_index = int(frame_index)
        with self._lock:
            entry = self._entries.get(frame_index)
            if entry is None:
                self._misses += 1
                return None
            self._entries.move_to_end(frame_index)
            self._hits += 1
        raw = _decode_compressed(entry)
        array = np.frombuffer(raw, dtype=np.dtype(entry.dtype)).reshape(entry.shape)
        if array.flags.writeable:
            array.setflags(write=False)
        return array

    def put(self, frame_index: int, frame: np.ndarray) -> bool:
        frame_index = int(frame_index)
        if not isinstance(frame, np.ndarray):
            raise TypeError("CompressedFrameCache.put 需要 numpy.ndarray")
        array = np.ascontiguousarray(frame)
        raw_bytes = int(array.nbytes)
        if raw_bytes > self._max_bytes:
            return False
        raw = array.tobytes()
        stored_codec, payload = _encode_compressed(self._codec, array, raw)
        size = len(payload)
        if size > self._max_bytes:
            return False
        entry = _CompressedEntry(
            shape=tuple(int(v) for v in array.shape),
            dtype=str(array.dtype),
            codec=stored_codec,
            payload=payload,
            raw_bytes=raw_bytes,
        )
        with self._lock:
            existing = self._entries.pop(frame_index, None)
            if existing is not None:
                self._bytes -= len(existing.payload)
                self._raw_bytes -= existing.raw_bytes
            self._entries[frame_index] = entry
            self._entries.move_to_end(frame_index)
            self._bytes += size
            self._raw_bytes += raw_bytes
            while self._bytes > self._max_bytes and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self._bytes -= len(evicted.payload)
                self._raw_bytes -= evicted.raw_bytes
                self._evictions += 1
            return True

    def contains(self, frame_index: int) -> bool:
        with self._lock:
            return int(frame_index) in self._entries

    def codec_for(self, frame_index: int) -> str | None:
        with self._lock:
            entry = self._entries.get(int(frame_index))
            return entry.codec if entry is not None else None

    def invalidate(self, frame_index: int | None = None) -> None:
        with self._lock:
            if frame_index is None:
                self._entries.clear()
                self._bytes = 0
                self._raw_bytes = 0
                return
            frame_index = int(frame_index)
            existing = self._entries.pop(frame_index, None)
            if existing is not None:
                self._bytes -= len(existing.payload)
                self._raw_bytes -= existing.raw_bytes

    def set_budget(self, max_bytes: int) -> None:
        if max_bytes < 0:
            raise ValueError(f"压缩帧缓存预算不能为负: {max_bytes}")
        with self._lock:
            self._max_bytes = int(max_bytes)
            while self._bytes > self._max_bytes and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self._bytes -= len(evicted.payload)
                self._raw_bytes -= evicted.raw_bytes
                self._evictions += 1

    def stats(self) -> CompressedCacheStats:
        with self._lock:
            return CompressedCacheStats(
                hits=self._hits,
                misses=self._misses,
                entries=len(self._entries),
                bytes=self._bytes,
                raw_bytes=self._raw_bytes,
                evictions=self._evictions,
                codec=self._codec,
            )
