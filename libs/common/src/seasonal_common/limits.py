"""Small in-memory sliding-window limiter (each service is one process)."""

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, status


class RateLimiter:
    def __init__(self, max_hits: int, window_seconds: int) -> None:
        self.max_hits = max_hits
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, *, max_hits: int | None = None) -> None:
        limit = self.max_hits if max_hits is None else max_hits
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= limit:
                retry = int(self.window - (now - hits[0])) + 1 if hits else self.window
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="too_many_attempts",
                    headers={"Retry-After": str(retry)},
                )
            hits.append(now)
            if len(self._hits) > 20_000:  # forget idle keys
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window]:
                    del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
