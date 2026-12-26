"""Login throttling: sliding windows keyed by account and by client IP.

With `VIDHI_REDIS_URL` set, windows live in Redis so every API instance shares them; otherwise
they are kept in process (fine for a single instance). Keys are hashed, so Redis never holds
e-mail addresses or IPs in clear. If Redis is unreachable, throttling fails open (sign-in keeps
working) and the failure is logged and counted, so an outage cannot lock every user out.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Protocol

from . import metrics
from .config import get_settings

log = logging.getLogger("vidhi.ratelimit")


class Window(Protocol):
    def blocked_for(self, key: str) -> float: ...
    def hit(self, key: str) -> None: ...
    def clear(self, key: str) -> None: ...


class MemoryWindow:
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

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisWindow:
    """Sorted set per key: members are attempts, scores their wall-clock time."""

    def __init__(self, client, name: str, limit: int, window_seconds: float):
        self.r, self.name, self.limit, self.window = client, name, limit, window_seconds

    def _key(self, key: str) -> str:
        return f"vidhi:rl:{self.name}:{hashlib.sha256(key.encode()).hexdigest()}"

    def _guard(self, fn, default):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - any Redis/network error
            metrics.ratelimit_errors.inc()
            log.error("rate limiter unavailable, failing open: %s", type(e).__name__)
            return default

    def blocked_for(self, key: str) -> float:
        def run():
            k, now = self._key(key), time.time()
            p = self.r.pipeline()
            p.zremrangebyscore(k, 0, now - self.window)
            p.zcard(k)
            p.zrange(k, 0, 0, withscores=True)
            _, count, oldest = p.execute()
            if count < self.limit or not oldest:
                return 0.0
            return max(0.0, oldest[0][1] + self.window - now)

        return self._guard(run, 0.0)

    def hit(self, key: str) -> None:
        def run():
            k, now = self._key(key), time.time()
            p = self.r.pipeline()
            p.zadd(k, {uuid.uuid4().hex: now})
            p.zremrangebyscore(k, 0, now - self.window)
            p.expire(k, int(self.window) + 1)
            p.execute()

        self._guard(run, None)

    def clear(self, key: str) -> None:
        self._guard(lambda: self.r.delete(self._key(key)), None)

    def reset(self) -> None:
        def run():
            for k in self.r.scan_iter(f"vidhi:rl:{self.name}:*"):
                self.r.delete(k)

        self._guard(run, None)


LIMITS = {
    "account": (5, 15 * 60),  # failed sign-ins per account
    "ip": (20, 15 * 60),  # failed sign-ins per address
    "register": (10, 60 * 60),  # new accounts per address; VIDHI_SIGNUPS_PER_HOUR changes the number
    "mail": (3, 60 * 60),  # reset and confirmation messages per recipient
    "mail_ip": (20, 60 * 60),  # the same, per requesting address
}

_windows: dict[str, MemoryWindow | RedisWindow] = {}
_built_for: str | None = None
_lock = threading.Lock()
_redis_client = None


def redis_client():
    """The shared Redis client, or None when Redis is not configured."""
    global _redis_client
    url = get_settings().redis_url
    if not url:
        return None
    if _redis_client is None:
        import redis

        _redis_client = redis.Redis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)
    return _redis_client


def set_redis_client(client) -> None:
    """Tests inject a fake Redis here."""
    global _redis_client, _built_for
    _redis_client = client
    _built_for = None


def _get(name: str) -> MemoryWindow | RedisWindow:
    global _built_for
    backend = get_settings().redis_url or "memory"
    with _lock:
        if _built_for != backend:
            client = redis_client()
            _windows.clear()
            for n, (limit, window) in LIMITS.items():
                if n == "register":
                    limit = get_settings().signups_per_hour
                _windows[n] = RedisWindow(client, n, limit, window) if client is not None else MemoryWindow(limit, window)
            _built_for = backend
        return _windows[name]


def account() -> MemoryWindow | RedisWindow:
    return _get("account")


def ip() -> MemoryWindow | RedisWindow:
    return _get("ip")


def get(name: str) -> MemoryWindow | RedisWindow:
    return _get(name)


def reset_all() -> None:
    for name in LIMITS:
        _get(name).reset()
