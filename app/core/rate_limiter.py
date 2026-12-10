"""Sliding-window rate limiter with Redis support and in-memory fallback."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Deque

from app.core.config import get_settings


class RateLimiter:
    """Per-user sliding-window rate limiter."""

    def __init__(self, max_requests: int | None = None, window_seconds: int = 60) -> None:
        settings = get_settings()
        self.max_requests = max_requests or settings.rate_limit_requests_per_minute
        self.window_seconds = window_seconds
        self._memory_buckets: dict[str, Deque[float]] = defaultdict(deque)
        self._redis = None

    async def _get_redis(self):
        if self._redis is None:
            settings = get_settings()
            if settings.app_env != "production" and not settings.use_celery:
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

        bucket = self._memory_buckets[key]
        window_start = now - self.window_seconds
        while bucket and bucket[0] < window_start:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
            return False, retry_after

        bucket.append(now)
        return True, 0


rate_limiter = RateLimiter()
