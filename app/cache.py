"""In-memory, per-process TTL cache for market data.

One web instance keeps its own cache. If the app scales to several instances, swap
this for a shared store (e.g. Redis/Render Key Value) behind the same get_or_fetch().
"""
from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Generic, TypeVar

from app.data import DOTENV_PATH, read_dotenv

DEFAULT_TTL_SECONDS = 300  # 5 minutes
DEFAULT_MAX_ENTRIES = 256  # bounds memory: oldest entries are evicted first
CACHE_TTL_ENV = "CACHE_TTL_SECONDS"

T = TypeVar("T")


@dataclass(frozen=True)
class Cached(Generic[T]):
    value: T
    fetched_at: datetime  # wall-clock (UTC) time the data was fetched, for display
    hit: bool  # True if served from cache


class TTLCache(Generic[T]):
    """Thread-safe TTL + LRU cache. Failed fetches raise and are never cached.

    A ttl of 0 disables caching (every call fetches). `clock` is injectable for tests.
    """

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ):
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be >= 0")
        self.ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        # key -> (expires_at on `clock`, value, fetched_at wall time)
        self._entries: OrderedDict[Hashable, tuple[float, T, datetime]] = OrderedDict()

    def get_or_fetch(self, key: Hashable, fetch: Callable[[], T]) -> Cached[T]:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                expires_at, value, fetched_at = entry
                if now < expires_at:
                    self._entries.move_to_end(key)
                    return Cached(value, fetched_at, hit=True)
                del self._entries[key]

        # Fetch outside the lock so one slow upstream call doesn't block other tickers.
        # Two concurrent misses on the same key may both fetch; the last one wins.
        value = fetch()
        fetched_at = datetime.now(timezone.utc)
        if self.ttl_seconds > 0:
            with self._lock:
                self._entries[key] = (self._clock() + self.ttl_seconds, value, fetched_at)
                self._entries.move_to_end(key)
                while len(self._entries) > self._max_entries:
                    self._entries.popitem(last=False)
        return Cached(value, fetched_at, hit=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


def cache_ttl_seconds(dotenv_path=DOTENV_PATH) -> float:
    """CACHE_TTL_SECONDS from the environment, then .env; defaults to 5 minutes."""
    raw = os.environ.get(CACHE_TTL_ENV) or read_dotenv(dotenv_path).get(CACHE_TTL_ENV)
    if raw is None or raw.strip() == "":
        return DEFAULT_TTL_SECONDS
    try:
        ttl = float(raw)
    except ValueError:
        raise ValueError(f"{CACHE_TTL_ENV} must be a number of seconds, got {raw!r}") from None
    if ttl < 0:
        raise ValueError(f"{CACHE_TTL_ENV} must be >= 0, got {raw!r}")
    return ttl
