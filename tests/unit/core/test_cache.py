import concurrent.futures

import numpy as np
import pytest

from qtracker.core.video.cache import FrameCache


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
