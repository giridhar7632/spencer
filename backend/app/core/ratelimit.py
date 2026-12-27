"""Per-user request rate limit: a token bucket per key, kept in process memory.

Right for one API instance (plan section 21). With several instances each would allow the full
rate, so scaling out means moving the buckets to Postgres or Redis; the ADR records this.
"""

import math
import time
from collections import OrderedDict
from collections.abc import Callable

from app.core.errors import AppError


class RateLimitedError(AppError):
    status_code = 429
    code = "RATE_LIMITED"
    title = "Too many requests"
    retryable = True

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(retry_after_seconds=retry_after_seconds)
        self.extra_headers = {"Retry-After": str(retry_after_seconds)}


class RateLimiter:
    """`burst` requests at once, refilled at `per_minute`. Least recently seen keys are dropped
    past `max_keys`, so memory stays bounded (a dropped key simply starts with a full bucket)."""

    def __init__(
        self,
        per_minute: int,
        burst: int,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._rate = per_minute / 60.0
        self._burst = float(burst)
        self._max_keys = max_keys
        self._clock = clock
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def check(self, key: str) -> None:
        """Take one token for `key`, or raise RateLimitedError."""
        now = self._clock()
        tokens, seen = self._buckets.pop(key, (self._burst, now))
        tokens = min(self._burst, tokens + (now - seen) * self._rate)
        if tokens < 1:
            self._buckets[key] = (tokens, now)
            raise RateLimitedError(max(1, math.ceil((1 - tokens) / self._rate)))
        self._buckets[key] = (tokens - 1, now)
        while len(self._buckets) > self._max_keys:
            self._buckets.popitem(last=False)
