"""Subscription and Plan repository."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.subscription import Plan, Subscription, Transaction


class SubscriptionRepository:
    """Data access methods for plans, subscriptions, and transactions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_plans(self, active_only: bool = True) -> Sequence[Plan]:
        stmt = select(Plan)
        if active_only:
            stmt = stmt.where(Plan.is_active.is_(True))
        stmt = stmt.order_by(Plan.price_monthly_usd.asc())
        res = await self.session.execute(stmt)
        return res.scalars().all()

    async def get_plan_by_code(self, code: str) -> Optional[Plan]:
        res = await self.session.execute(select(Plan).where(Plan.code == code.upper()))
        return res.scalar_one_or_none()

    async def get_active_subscription(self, user_id: uuid.UUID) -> Optional[Subscription]:
        now = datetime.now(timezone.utc)
        res = await self.session.execute(
            select(Subscription)
            .where(
                Subscription.user_id == user_id,
                Subscription.status == "active",
            )
            .order_by(Subscription.started_at.desc())
            .limit(1)
        )
        sub = res.scalar_one_or_none()
        if sub and sub.expires_at:
            exp = sub.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            if exp < now:
                sub.status = "expired"
                await self.session.flush()
                return None
        return sub

    async def get_user_plan(self, user_id: uuid.UUID) -> Plan:
        """Return the user's active Plan, falling back to FREE."""
        sub = await self.get_active_subscription(user_id)
        if sub is not None and sub.plan is not None:
            return sub.plan
        free = await self.get_plan_by_code("FREE")
        if free is None:
            # Emergency default if seed wasn't run yet
            free = Plan(
                code="FREE",
                name="Free",
                description="Default free plan",
                price_monthly_usd=Decimal("0.00"),
                daily_ai_limit=10,
                daily_doc_limit=15,
                max_file_size_mb=10,
                max_pages_per_doc=25,
            )
            self.session.add(free)
            await self.session.flush()
        return free

    async def assign_plan(
        self,
        user_id: uuid.UUID,
        plan_code: str,
        duration_days: Optional[int] = None,
        provider: str = "admin_manual",
        notes: Optional[str] = None,
    ) -> Subscription:
        """Switch a user to the specified plan and log a transaction."""
        plan = await self.get_plan_by_code(plan_code)
        if plan is None:
            raise ValueError(f"Unknown plan code: {plan_code}")

        # Deactivate previous active subscriptions
        existing = await self.session.execute(
            select(Subscription).where(
                Subscription.user_id == user_id,
                Subscription.status == "active",
            )
        )
        for old_sub in existing.scalars().all():
            old_sub.status = "cancelled"

        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=duration_days)
            if duration_days
            else None
        )
        sub = Subscription(
            user_id=user_id,
            plan_id=plan.id,
            status="active",
            expires_at=expires_at,
        )
        self.session.add(sub)

        tx = Transaction(
            user_id=user_id,
            plan_id=plan.id,
            amount_usd=plan.price_monthly_usd,
            currency="USD",
            status="completed",
            provider=provider,
            notes=notes or f"Assigned plan {plan.code}",
        )
        self.session.add(tx)
        await self.session.flush()
        return sub

    async def update_plan_limits(
        self,
        plan_code: str,
        daily_ai_limit: Optional[int] = None,
        daily_doc_limit: Optional[int] = None,
        max_file_size_mb: Optional[int] = None,
        max_pages_per_doc: Optional[int] = None,
    ) -> Optional[Plan]:
        plan = await self.get_plan_by_code(plan_code)
        if plan is None:
            return None
        if daily_ai_limit is not None:
            plan.daily_ai_limit = daily_ai_limit
        if daily_doc_limit is not None:
            plan.daily_doc_limit = daily_doc_limit
        if max_file_size_mb is not None:
            plan.max_file_size_mb = max_file_size_mb
        if max_pages_per_doc is not None:
            plan.max_pages_per_doc = max_pages_per_doc
        await self.session.flush()
        return plan

    async def subscription_breakdown(self) -> dict[str, int]:
        res = await self.session.execute(
            select(Plan.code, func.count(Subscription.id))
            .join(Subscription, Subscription.plan_id == Plan.id)
            .where(Subscription.status == "active")
            .group_by(Plan.code)
        )
        return {code: int(cnt) for code, cnt in res.all()}
