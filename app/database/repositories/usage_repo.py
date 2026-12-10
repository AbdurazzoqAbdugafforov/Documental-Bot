"""Usage tracking, daily quota enforcement, and analytics repository."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import QuotaExceededError
from app.database.models.usage import UsageLog
from app.database.repositories.subscription_repo import SubscriptionRepository

AI_ACTION_TYPES = {"ai_request", "ai_pdf", "translate", "generate"}
DOC_ACTION_TYPES = {"convert", "ocr", "doc_operation"}


class UsageRepository:
    """Records and queries user usage logs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def log(
        self,
        user_id: uuid.UUID,
        action_type: str,
        service_name: str,
        ai_provider: Optional[str] = None,
        tokens_used: int = 0,
        success: bool = True,
        error_message: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> UsageLog:
        entry = UsageLog(
            user_id=user_id,
            action_type=action_type,
            service_name=service_name,
            ai_provider=ai_provider,
            tokens_used=tokens_used,
            success=success,
            error_message=error_message[:2000] if error_message else None,
            duration_ms=duration_ms,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def count_today(self, user_id: uuid.UUID, action_types: set[str]) -> int:
        start_of_day = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        res = await self.session.execute(
            select(func.count(UsageLog.id)).where(
                UsageLog.user_id == user_id,
                UsageLog.action_type.in_(action_types),
                UsageLog.success.is_(True),
                UsageLog.created_at >= start_of_day,
            )
        )
        return int(res.scalar_one())

    async def count_user_total(self, user_id: uuid.UUID) -> int:
        res = await self.session.execute(
            select(func.count(UsageLog.id)).where(UsageLog.user_id == user_id)
        )
        return int(res.scalar_one())

    async def check_quota(self, user_id: uuid.UUID, is_ai: bool) -> tuple[int, int, str]:
        """
        Verify whether user has remaining daily quota.
        Returns (used_today, limit, plan_code) or raises QuotaExceededError.
        """
        sub_repo = SubscriptionRepository(self.session)
        plan = await sub_repo.get_user_plan(user_id)
        if is_ai:
            used = await self.count_today(user_id, AI_ACTION_TYPES)
            limit = plan.daily_ai_limit
        else:
            used = await self.count_today(user_id, DOC_ACTION_TYPES)
            limit = plan.daily_doc_limit

        if used >= limit:
            raise QuotaExceededError(
                f"Daily quota exceeded ({used}/{limit}) for plan {plan.code}"
            )
        return used, limit, plan.code

    async def count_total_ai_requests(self) -> int:
        res = await self.session.execute(
            select(func.count(UsageLog.id)).where(
                UsageLog.action_type.in_(AI_ACTION_TYPES)
            )
        )
        return int(res.scalar_one())

    async def count_recent_errors(self, hours: int = 24) -> int:
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        res = await self.session.execute(
            select(func.count(UsageLog.id)).where(
                UsageLog.success.is_(False),
                UsageLog.created_at >= since,
            )
        )
        return int(res.scalar_one())

    async def recent_errors(self, limit: int = 30) -> Sequence[UsageLog]:
        res = await self.session.execute(
            select(UsageLog)
            .where(UsageLog.success.is_(False))
            .order_by(UsageLog.created_at.desc())
            .limit(limit)
        )
        return res.scalars().all()
