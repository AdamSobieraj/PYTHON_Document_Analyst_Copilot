"""API rate limiting (boundary guard — pure logic, no business rules).

A per-key sliding window: at most ``limit`` accepted events per
``window_seconds``. Rejected calls are not counted, so a client hammering
the limit does not extend its own cooldown. The clock is injectable for
deterministic tests.

Thread-safe: FastAPI runs sync endpoints in a worker thread pool, so
concurrent requests share one limiter instance.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    """Per-key sliding-window counter (keys are caller IPs in the API)."""

    def __init__(
        self,
        limit: int,
        window_seconds: float,
        *,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        self._limit = limit
        self._window = window_seconds
        self._now = now
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Record one accepted event for ``key``; True while within the limit."""
        with self._lock:
            now = self._now()
            cutoff = now - self._window
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self._limit:
                self._sweep_dead_keys(cutoff)
                return False
            hits.append(now)
            self._sweep_dead_keys(cutoff)
            return True

    def _sweep_dead_keys(self, cutoff: float) -> None:
        """Drop keys whose newest hit already left the window.

        The hit deques are time-ordered, so ``hits[-1] <= cutoff`` means
        EVERY hit for that key is stale — O(1) per key. Without this, a
        flood of distinct clients that never return would grow the map
        without bound (one stale deque per client, forever).
        """
        dead = [key for key, hits in self._hits.items() if hits and hits[-1] <= cutoff]
        for key in dead:
            del self._hits[key]
