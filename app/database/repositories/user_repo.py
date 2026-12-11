"""User repository."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.base import utcnow
from app.database.models.subscription import Plan, Subscription
from app.database.models.user import User


class UserRepository:
    """Data access methods for User entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: uuid.UUID) -> Optional[User]:
        result = await self.session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_by_telegram_id(self, telegram_id: int) -> Optional[User]:
        result = await self.session.execute(
            select(User).where(User.telegram_id == telegram_id)
        )
        return result.scalar_one_or_none()

    async def get_or_create(
        self,
        telegram_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        language_code: Optional[str] = None,
    ) -> tuple[User, bool]:
        """Fetch existing user or register a new one with default FREE subscription."""
        user = await self.get_by_telegram_id(telegram_id)
        admin_ids = set(get_settings().admin_ids_list)

        if user is not None:
            now = utcnow()
            changed = False
            if user.username != username:
                user.username = username
                changed = True
            if user.first_name != first_name:
                user.first_name = first_name
                changed = True
            if user.last_name != last_name:
                user.last_name = last_name
                changed = True
            last_act = user.last_active_at
            if last_act and last_act.tzinfo is None:
                last_act = last_act.replace(tzinfo=timezone.utc)
            if not last_act or (now - last_act).total_seconds() >= 60:
                user.last_active_at = now
                changed = True
            should_be_admin = telegram_id in admin_ids
            if user.is_admin != should_be_admin:
                user.is_admin = should_be_admin
                changed = True
            if changed:
                await self.session.flush()
            return user, False

        lang = "en"
        if language_code:
            lc = language_code.lower()[:2]
            if lc in ("uz", "ru", "en"):
                lang = lc

        user = User(
            telegram_id=telegram_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
            language=lang,
            is_admin=telegram_id in admin_ids,
            last_active_at=utcnow(),
        )
        self.session.add(user)
        await self.session.flush()

        # Attach default FREE subscription if plans are seeded
        plan_result = await self.session.execute(select(Plan).where(Plan.code == "FREE"))
        free_plan = plan_result.scalar_one_or_none()
        if free_plan is not None:
            sub = Subscription(user_id=user.id, plan_id=free_plan.id, status="active")
            self.session.add(sub)
            await self.session.flush()

        return user, True

    async def update_language(self, user: User, language: str) -> User:
        user.language = language
        user.last_active_at = utcnow()
        await self.session.flush()
        return user

    async def set_blocked(self, user_id: uuid.UUID, blocked: bool) -> Optional[User]:
        user = await self.get_by_id(user_id)
        if user is None:
            return None
        user.is_blocked = blocked
        await self.session.flush()
        return user

    async def search(
        self, query: str = "", limit: int = 50, offset: int = 0
    ) -> Sequence[User]:
        stmt = select(User).order_by(User.created_at.desc()).limit(limit).offset(offset)
        if query.strip():
            q = query.strip()[:100]
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            conditions = [
                User.username.ilike(pattern, escape="\\"),
                User.first_name.ilike(pattern, escape="\\"),
                User.last_name.ilike(pattern, escape="\\"),
            ]
            if q.isdigit():
                conditions.append(User.telegram_id == int(q))
            stmt = stmt.where(or_(*conditions))
        result = await self.session.execute(stmt)
        return result.scalars().all()

    async def count_total(self) -> int:
        res = await self.session.execute(select(func.count(User.id)))
        return int(res.scalar_one())

    async def count_active_since(self, hours: int = 24) -> int:
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        res = await self.session.execute(
            select(func.count(User.id)).where(User.last_active_at >= since)
        )
        return int(res.scalar_one())

    async def count_registered_today(self) -> int:
        start_of_day = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        res = await self.session.execute(
            select(func.count(User.id)).where(User.created_at >= start_of_day)
        )
        return int(res.scalar_one())

    async def list_all_for_broadcast(
        self, target_language: Optional[str] = None
    ) -> Sequence[User]:
        stmt = select(User).where(User.is_blocked.is_(False))
        if target_language:
            stmt = stmt.where(User.language == target_language)
        res = await self.session.execute(stmt)
        return res.scalars().all()
