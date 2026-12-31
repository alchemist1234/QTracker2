import concurrent.futures

import numpy as np
import pytest

from qtracker.core.video.cache import CompressedFrameCache, FrameCache


def _frame(value: int, pixels: int = 8) -> np.ndarray:
    return np.full((pixels, pixels, 3), value, dtype=np.uint8)


def test_cache_lru_eviction_and_stats():
    f1, f2, f3 = _frame(1), _frame(2), _frame(3)
    budget = f1.nbytes * 2
    cache = FrameCache(budget)
    assert cache.get(1) is None
    assert cache.put(1, f1) and cache.put(2, f2)
    assert cache.get(1) is f1  # refresh frame 1 recency
    assert cache.put(3, f3) is True
    # frame 2 was least recently used -> evicted
    assert cache.get(2) is None
    assert cache.get(1) is f1 and cache.get(3) is f3
    stats = cache.stats()
    assert stats.entries == 2
    assert stats.bytes == f1.nbytes + f2.nbytes
    assert stats.hits == 3
    assert stats.misses == 2
    assert stats.evictions == 1
    assert cache.contains(1) and not cache.contains(2)

    # Overwriting updates bytes and keeps within budget
    bigger = _frame(9, pixels=4)
    assert cache.put(1, bigger) is True
    stats = cache.stats()
    assert stats.bytes == bigger.nbytes + f2.nbytes
    assert stats.entries == 2


def test_cache_rejects_oversized_frame_and_invalidate():
    cache = FrameCache(100)
    big = np.zeros((100, 100, 3), dtype=np.uint8)
    assert cache.put(1, big) is False
    assert cache.stats().entries == 0
    assert cache.get(1) is None

    small = _frame(1, 2)
    assert cache.put(1, small) is True
    assert not small.flags.writeable  # put makes cached arrays read-only
    cache.invalidate(1)
    assert not cache.contains(1)
    assert cache.stats().bytes == 0
    cache.put(2, _frame(2, 2))
    cache.invalidate()
    assert cache.stats().entries == 0

    cache.put(3, _frame(3, 4))
    cache.set_budget(10)
    assert cache.stats().entries == 0
    assert cache.stats().evictions >= 1
    with pytest.raises(ValueError):
        FrameCache(-1)
    with pytest.raises(ValueError):
        cache.set_budget(-1)
    with pytest.raises(TypeError):
        cache.put(1, "not-an-array")  # type: ignore[arg-type]


def test_cache_thread_safety_smoke():
    cache = FrameCache(1024 * 1024)
    frames = {i: _frame(i, 16) for i in range(50)}

    def worker(worker_id: int):
        for step in range(200):
            index = (worker_id * 17 + step) % 50
            if step % 3 == 0:
                cache.put(index, frames[index])
            cache.get(index)
            if step % 37 == 0:
                cache.stats()

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(6)))
    stats = cache.stats()
    assert stats.entries <= 50
    assert stats.bytes >= 0
    assert stats.hits + stats.misses == 6 * 200


def _gradient_frame() -> np.ndarray:
    x = np.arange(32, dtype=np.uint8)[None, :, None]
    y = np.arange(32, dtype=np.uint8)[:, None, None]
    return np.ascontiguousarray(
        np.concatenate([x + np.zeros_like(y), y + np.zeros_like(x), np.zeros_like(x + y)], axis=2)
    )


def test_compressed_cache_roundtrip_codecs_and_raw_fallback():
    frame = _gradient_frame()
    for codec in ("zstd", "lz4"):
        cache = CompressedFrameCache(1024 * 1024, codec=codec)
        assert cache.put(3, frame) is True
        assert cache.contains(3)
        assert cache.codec_for(3) == codec
        assert cache.get(2) is None
        restored = cache.get(3)
        assert restored is not None
        assert restored.flags.writeable is False
        assert np.array_equal(restored, frame)
        stats = cache.stats()
        assert stats.entries == 1 and stats.hits == 1 and stats.misses == 1
        assert stats.raw_bytes == frame.nbytes
        assert stats.bytes < frame.nbytes
        cache.invalidate(3)
        assert not cache.contains(3)
        assert cache.stats().bytes == 0

    # Incompressible data falls back to raw storage without growing.
    rng = np.random.default_rng(7)
    noise = rng.integers(0, 256, size=(32, 32, 3), dtype=np.uint8)
    cache = CompressedFrameCache(1024 * 1024, codec="zstd")
    assert cache.put(1, noise)
    assert cache.codec_for(1) == "raw"
    assert cache.stats().bytes == noise.nbytes
    assert np.array_equal(cache.get(1), noise)

    with pytest.raises(ValueError):
        CompressedFrameCache(1024, codec="bad")
    with pytest.raises(ValueError):
        CompressedFrameCache(-1)
    with pytest.raises(TypeError):
        cache.put(1, "bad")  # type: ignore[arg-type]


def test_compressed_cache_budget_eviction_and_thread_safety():
    rng = np.random.default_rng(11)
    frames = {i: rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8) for i in range(10)}
    one = frames[0].nbytes
    cache = CompressedFrameCache(one * 2, codec="zstd")
    assert cache.put(1, frames[1]) and cache.put(2, frames[2])
    assert cache.get(1) is not None  # refresh recency
    assert cache.put(3, frames[3])
    assert not cache.contains(2) and cache.contains(1) and cache.contains(3)
    assert cache.stats().evictions == 1
    cache.set_budget(one)
    assert cache.stats().entries == 1
    cache.invalidate()
    assert cache.stats().entries == 0

    bigger = np.zeros((128, 128, 3), dtype=np.uint8)
    small = CompressedFrameCache(100)
    assert small.put(1, bigger) is False
    assert small.stats().entries == 0

    threaded = CompressedFrameCache(one * 5, codec="lz4")

    def worker(worker_id: int):
        for step in range(80):
            index = (worker_id * 7 + step) % 10
            if step % 3 == 0:
                threaded.put(index, frames[index])
            threaded.get(index)
            if step % 19 == 0:
                threaded.stats()

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(worker, range(5)))
    assert threaded.stats().entries <= 10
    assert threaded.stats().bytes <= one * 5
