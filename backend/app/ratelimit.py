"""Login throttling.

In-process sliding window keyed by account and by client IP. Adequate for a single API
instance; with several instances, back this with Redis so limits are shared.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class SlidingWindow:
    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits[key]
        while q and q[0] <= now - self.window:
            q.popleft()
        return q

    def blocked_for(self, key: str) -> float:
        """Seconds until `key` may try again; 0 if allowed."""
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if len(q) < self.limit:
                return 0.0
            return max(0.0, q[0] + self.window - now)

    def hit(self, key: str) -> None:
        with self._lock:
            self._prune(key, time.monotonic()).append(time.monotonic())

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


# 5 failed attempts per account / 20 per IP in 15 minutes.
account_failures = SlidingWindow(limit=5, window_seconds=15 * 60)
ip_failures = SlidingWindow(limit=20, window_seconds=15 * 60)


def reset_all() -> None:
    for w in (account_failures, ip_failures):
        with w._lock:
            w._hits.clear()
