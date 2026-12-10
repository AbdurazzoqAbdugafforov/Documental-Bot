"""Database session and Admin authentication dependencies."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Optional

from fastapi import Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import verify_admin_api_key
from app.database.session import get_session_factory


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
    x_admin_key: Optional[str] = Header(default=None, alias="X-Admin-Key"),
    api_key: Optional[str] = Query(default=None),
) -> None:
    """Reject unauthorized requests to Admin endpoints."""
    candidate = x_admin_key or api_key or ""
    if not verify_admin_api_key(candidate):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing admin API key.",
        )
