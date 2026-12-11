"""Database session and Admin authentication dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Optional

from fastapi import Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.rate_limiter import RateLimiter
from app.core.security import verify_admin_api_key
from app.database.session import get_session_factory

logger = get_logger(__name__)

# Protect Admin API against brute-force key guessing and request floods
_admin_rate_limiter = RateLimiter(max_requests=60, window_seconds=60)
_admin_fail_limiter = RateLimiter(max_requests=10, window_seconds=300)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "unknown")[:64]


async def get_db() -> AsyncIterator[AsyncSession]:
    """Yield an async SQLAlchemy session with automatic commit/rollback."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def require_admin(
    request: Request,
    x_admin_key: Optional[str] = Header(default=None, alias="X-Admin-Key"),
) -> None:
    """Reject unauthorized or brute-forced requests to Admin endpoints."""
    ip = _client_ip(request)

    allowed, retry_after = await _admin_rate_limiter.is_allowed(f"admin_ip:{ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )

    candidate = x_admin_key or ""
    if not verify_admin_api_key(candidate):
        fail_allowed, fail_retry = await _admin_fail_limiter.is_allowed(f"admin_fail:{ip}")
        logger.warning("admin_auth_failed", client_ip=ip, path=request.url.path)
        if not fail_allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed authentication attempts. Temporarily locked.",
                headers={"Retry-After": str(fail_retry)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing admin API key.",
        )
