"""Admin repository for announcements and dynamic system settings."""

from __future__ import annotations

import uuid
from typing import Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.base import utcnow
from app.database.models.admin import Announcement, SystemSetting


class AdminRepository:
    """Data access for announcements and system settings."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_announcement(
        self,
        title: str,
        message: str,
        target_language: Optional[str] = None,
        target_plan: Optional[str] = None,
        created_by_user_id: Optional[uuid.UUID] = None,
    ) -> Announcement:
        ann = Announcement(
            title=title,
            message=message,
            target_language=target_language or None,
            target_plan=target_plan or None,
            created_by_user_id=created_by_user_id,
        )
        self.session.add(ann)
        await self.session.flush()
        return ann

    async def list_announcements(self, limit: int = 30) -> Sequence[Announcement]:
        res = await self.session.execute(
            select(Announcement).order_by(Announcement.created_at.desc()).limit(limit)
        )
        return res.scalars().all()

    async def mark_announcement_sent(self, announcement_id: uuid.UUID, sent_count: int) -> None:
        res = await self.session.execute(
            select(Announcement).where(Announcement.id == announcement_id)
        )
        ann = res.scalar_one_or_none()
        if ann:
            ann.sent_count = sent_count
            ann.sent_at = utcnow()
            await self.session.flush()

    async def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        res = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        setting = res.scalar_one_or_none()
        return setting.value if setting else default

    async def set_setting(
        self, key: str, value: str, value_type: str = "str", description: Optional[str] = None
    ) -> SystemSetting:
        res = await self.session.execute(select(SystemSetting).where(SystemSetting.key == key))
        setting = res.scalar_one_or_none()
        if setting is None:
            setting = SystemSetting(
                key=key, value=value, value_type=value_type, description=description
            )
            self.session.add(setting)
        else:
            setting.value = value
            setting.value_type = value_type
            if description is not None:
                setting.description = description
        await self.session.flush()
        return setting

    async def list_settings(self) -> Sequence[SystemSetting]:
        res = await self.session.execute(select(SystemSetting).order_by(SystemSetting.key.asc()))
        return res.scalars().all()
