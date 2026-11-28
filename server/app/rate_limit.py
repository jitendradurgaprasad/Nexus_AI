from collections import defaultdict, deque
import time
from fastapi import HTTPException, status

from .config import settings


class SlidingWindowRateLimiter:
    """Simple per-key sliding window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        if self.max_requests <= 0:
            return
        now = time.monotonic()
        cutoff = now - self.window_seconds
        q = self._hits[key]
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded ({self.max_requests} requests/min). Please wait a moment.",
            )
        q.append(now)


chat_rate_limiter = SlidingWindowRateLimiter(max_requests=settings.rate_limit_per_minute)
