"""Token-bucket rate limiter, one bucket per client.

State is held in this process, so with N replicas a client can get up to N times the limit.
"""

import time
from collections.abc import Callable


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._capacity = float(per_minute)
        self._per_second = per_minute / 60
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}

    def acquire(self, client: str) -> float:
        """Take a token. Returns 0 if allowed, else the seconds until one is available."""
        now = self._clock()
        tokens, updated = self._buckets.get(client, (self._capacity, now))
        tokens = min(self._capacity, tokens + (now - updated) * self._per_second)
        allowed = tokens >= 1
        self._buckets[client] = (tokens - 1 if allowed else tokens, now)
        return 0 if allowed else (1 - tokens) / self._per_second
