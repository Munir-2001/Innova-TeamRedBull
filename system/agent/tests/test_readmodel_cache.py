"""The read-model LRU cache: one build per key, retries after a failure, LRU eviction."""

import threading
import time

import pytest

from innova_agent.readmodel.service import _LruCache


def test_cache_builds_a_key_once_under_concurrent_misses() -> None:
    cache = _LruCache(4)
    calls: list[int] = []

    def build() -> int:
        calls.append(1)
        time.sleep(0.05)
        return 42

    results: list[int] = []
    threads = [
        threading.Thread(target=lambda: results.append(cache.get(("k",), build))) for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [42] * 8 and len(calls) == 1


def test_cache_retries_after_a_failed_build_and_evicts_lru() -> None:
    cache = _LruCache(2)

    def boom() -> int:
        raise RuntimeError("store down")

    with pytest.raises(RuntimeError):
        cache.get(("k",), boom)
    assert cache.get(("k",), lambda: 1) == 1
    cache.get(("a",), lambda: 2)
    cache.get(("k",), lambda: -1)  # hit: refreshes k
    cache.get(("b",), lambda: 3)  # evicts a, the least recently used
    assert cache.get(("k",), lambda: -1) == 1
    assert cache.get(("a",), lambda: 9) == 9
