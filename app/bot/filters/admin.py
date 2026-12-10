"""Admin authorization filter."""

from __future__ import annotations

from aiogram.filters import BaseFilter
from aiogram.types import CallbackQuery, Message

from app.core.config import get_settings


class IsAdminFilter(BaseFilter):
    """Allows only authorized administrators."""

    async def __call__(self, event: Message | CallbackQuery, db_user=None) -> bool:
        if db_user is not None and getattr(db_user, "is_admin", False):
            return True
        tg_user = getattr(event, "from_user", None)
        if tg_user is None:
            return False
        return tg_user.id in set(get_settings().admin_ids_list)
