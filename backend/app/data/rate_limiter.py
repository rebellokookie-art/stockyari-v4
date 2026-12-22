"""Thread-safe Token Bucket Rate Limiter and Timestamped TTL Cache for Broker APIs."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Generic, Optional, TypeVar
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
T = TypeVar("T")


class RateLimitExceededError(RuntimeError):
    """Raised when a rate-limited request cannot acquire capacity within timeout."""


class TokenBucketRateLimiter:
    """Thread-safe token-bucket rate limiter respecting broker API quotas."""

    def __init__(self, rate_per_sec: float = 8.0, burst: int = 12):
        self.rate_per_sec = max(0.1, float(rate_per_sec))
        self.burst = max(1, int(burst))
        self._tokens = float(self.burst)
        self._last_refill = time.monotonic()
        self._lock = threading.Lock()
        self.total_acquired = 0
        self.total_throttled = 0

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(float(self.burst), self._tokens + elapsed * self.rate_per_sec)
        self._last_refill = now

    def try_acquire(self, tokens: float = 1.0) -> bool:
        with self._lock:
            self._refill()
            if self._tokens >= tokens:
                self._tokens -= tokens
                self.total_acquired += 1
                return True
            self.total_throttled += 1
            return False

    def acquire(self, tokens: float = 1.0, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            if self.try_acquire(tokens):
                return True
            if time.monotonic() >= deadline:
                return False
            wait_s = min(0.05, max(0.005, (tokens / self.rate_per_sec) * 0.5))
            time.sleep(wait_s)


class SharedPacer:
    """Paces requests across the API and worker processes, which use the same broker key."""

    def __init__(self, ledger: Any, name: str, rate_per_sec: float):
        self.ledger = ledger
        self.name = name
        self.interval = 1.0 / rate_per_sec

    def acquire(self, tokens: float = 1.0, timeout: float = 5.0) -> bool:
        wait = self.ledger.reserve_slot(self.name, self.interval * tokens, timeout)
        if wait is None:
            return False
        time.sleep(wait)
        return True


@dataclass
class TimedCacheEntry(Generic[T]):
    value: T
    last_updated_at: datetime


class TTLCache(Generic[T]):
    """Thread-safe in-memory cache that preserves last_updated_at for CACHED status."""

    def __init__(self, ttl_seconds: float = 300.0, max_items: int = 10000):
        self.ttl_seconds = max(1.0, float(ttl_seconds))
        self.max_items = max(10, int(max_items))
        self._store: Dict[str, TimedCacheEntry[T]] = {}
        self._lock = threading.Lock()

    def set(self, key: str, value: T, updated_at: Optional[datetime] = None) -> None:
        ts = (updated_at or datetime.now(IST)).astimezone(IST)
        with self._lock:
            if len(self._store) >= self.max_items and key not in self._store:
                oldest_key = min(self._store, key=lambda k: self._store[k].last_updated_at)
                self._store.pop(oldest_key, None)
            self._store[key] = TimedCacheEntry(value=value, last_updated_at=ts)

    def get(self, key: str, allow_expired: bool = False) -> Optional[TimedCacheEntry[T]]:
        now = datetime.now(IST)
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            age = (now - entry.last_updated_at).total_seconds()
            if not allow_expired and age > self.ttl_seconds:
                return None
            return entry

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            latest = max((e.last_updated_at for e in self._store.values()), default=None)
            return {
                "size": len(self._store),
                "ttl_seconds": self.ttl_seconds,
                "last_updated_at": latest.isoformat() if latest else None,
            }
