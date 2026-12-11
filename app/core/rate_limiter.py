"""Sliding-window rate limiter with Redis support and in-memory fallback."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Deque

from app.core.config import get_settings


class RateLimiter:
    """Per-user / per-IP sliding-window rate limiter with bounded in-memory storage."""

    MAX_MEMORY_KEYS = 10_000

    def __init__(self, max_requests: int | None = None, window_seconds: int = 60) -> None:
        settings = get_settings()
        self.max_requests = max_requests or settings.rate_limit_requests_per_minute
        self.window_seconds = window_seconds
        self._memory_buckets: dict[str, Deque[float]] = defaultdict(deque)
        self._redis = None
        self._last_prune: float = 0.0

    def _prune_memory(self, now: float) -> None:
        """Evict expired keys so random-IP floods cannot exhaust server RAM."""
        if (now - self._last_prune) < self.window_seconds and len(self._memory_buckets) < self.MAX_MEMORY_KEYS:
            return
        self._last_prune = now
        window_start = now - self.window_seconds
        expired = [k for k, b in self._memory_buckets.items() if not b or b[-1] < window_start]
        for k in expired:
            self._memory_buckets.pop(k, None)
        # Hard cap: drop oldest keys if still above ceiling
        if len(self._memory_buckets) >= self.MAX_MEMORY_KEYS:
            overflow = len(self._memory_buckets) - (self.MAX_MEMORY_KEYS // 2)
            for k in list(self._memory_buckets.keys())[:overflow]:
                self._memory_buckets.pop(k, None)

    async def _get_redis(self):
        if self._redis is None:
            settings = get_settings()
            if not (settings.use_redis or settings.use_celery):
                self._redis = False
                return None
            try:
                import redis.asyncio as aioredis

                client = aioredis.from_url(
                    settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=0.3,
                    socket_timeout=0.3,
                )
                await client.ping()
                self._redis = client
            except Exception:
                self._redis = False
        return self._redis if self._redis else None

    async def is_allowed(self, key: str) -> tuple[bool, int]:
        """
        Check if request for `key` is allowed.
        Returns (allowed, retry_after_seconds).
        """
        now = time.time()
        redis_client = await self._get_redis()

        if redis_client is not None:
            redis_key = f"docuai:rl:{key}"
            window_start = now - self.window_seconds
            try:
                pipe = redis_client.pipeline()
                pipe.zremrangebyscore(redis_key, 0, window_start)
                pipe.zcard(redis_key)
                pipe.zadd(redis_key, {str(now): now})
                pipe.expire(redis_key, self.window_seconds + 5)
                _, current_count, _, _ = await pipe.execute()
                if current_count >= self.max_requests:
                    return False, max(1, int(self.window_seconds / 2))
                return True, 0
            except Exception:
                # Fall back to in-memory if Redis hiccups
                pass

        self._prune_memory(now)
        bucket = self._memory_buckets[key]
        window_start = now - self.window_seconds
        while bucket and bucket[0] < window_start:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
            return False, retry_after

        bucket.append(now)
        return True, 0

    def reset_memory(self) -> None:
        """Clear in-memory buckets (useful for tests)."""
        self._memory_buckets.clear()


rate_limiter = RateLimiter()
