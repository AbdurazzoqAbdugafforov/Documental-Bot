"""Database session, user auth, block check, and rate-limiting middleware."""

from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.i18n import t
from app.core.logging import get_logger
from app.core.rate_limiter import rate_limiter
from app.database.repositories.subscription_repo import SubscriptionRepository
from app.database.repositories.user_repo import UserRepository
from app.database.session import get_session_factory

logger = get_logger(__name__)


class UserContextMiddleware(BaseMiddleware):
    """Injects DB session, authenticated User, language, and active Plan into handlers."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tg_user = getattr(event, "from_user", None)
        if tg_user is None:
            return await handler(event, data)

        # Rate limit check per Telegram user
        allowed, retry_after = await rate_limiter.is_allowed(f"tg:{tg_user.id}")
        if not allowed:
            msg = t("common.error_rate_limit", "en", seconds=retry_after)
            if isinstance(event, Message):
                await event.answer(msg)
            elif isinstance(event, CallbackQuery):
                await event.answer(msg, show_alert=True)
            return None

        factory = get_session_factory()
        async with factory() as session:
            try:
                user_repo = UserRepository(session)
                db_user, is_new_user = await user_repo.get_or_create(
                    telegram_id=tg_user.id,
                    username=tg_user.username,
                    first_name=tg_user.first_name,
                    last_name=tg_user.last_name,
                    language_code=tg_user.language_code,
                )

                if db_user.is_blocked:
                    blocked_msg = t("common.error_blocked", db_user.language)
                    if isinstance(event, Message):
                        await event.answer(blocked_msg)
                    elif isinstance(event, CallbackQuery):
                        await event.answer(blocked_msg, show_alert=True)
                    await session.commit()
                    return None

                sub_repo = SubscriptionRepository(session)
                plan = await sub_repo.get_user_plan(db_user.id)

                data["session"] = session
                data["db_user"] = db_user
                data["is_new_user"] = is_new_user
                data["lang"] = db_user.language
                data["user_plan"] = plan

                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                logger.exception("handler_unhandled_error", telegram_id=tg_user.id)
                raise
