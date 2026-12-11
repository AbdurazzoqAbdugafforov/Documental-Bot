"""Telegram Bot application factory and runner."""

from __future__ import annotations

import asyncio

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

from app.bot.handlers import ai_pdf, converter, generator, ocr, start, translator
from app.bot.middlewares.context import UserContextMiddleware
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.core.security import cleanup_expired_temp_files
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session, init_db

logger = get_logger(__name__)


def create_dispatcher() -> Dispatcher:
    """Create and configure the aiogram Dispatcher with middleware and all routers."""
    storage = MemoryStorage()
    settings = get_settings()
    if settings.use_redis and settings.redis_url:
        try:
            from aiogram.fsm.storage.redis import RedisStorage

            storage = RedisStorage.from_url(settings.redis_url)
        except Exception as exc:
            logger.warning("redis_fsm_fallback_to_memory", error=str(exc))

    dp = Dispatcher(storage=storage)

    mw = UserContextMiddleware()
    dp.message.middleware(mw)
    dp.callback_query.middleware(mw)

    dp.include_router(start.router)
    dp.include_router(ai_pdf.router)
    dp.include_router(converter.router)
    dp.include_router(ocr.router)
    dp.include_router(translator.router)
    dp.include_router(generator.router)
    dp.include_router(start.fallback_router)
    return dp


def create_bot() -> Bot:
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. Please copy .env.example to .env and add your token."
        )
    return Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def _periodic_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(1800)
        try:
            removed = cleanup_expired_temp_files()
            if removed:
                logger.info("periodic_temp_cleanup", removed=removed)
        except Exception as exc:
            logger.warning("periodic_temp_cleanup_error", error=str(exc))


async def register_bot_commands(bot: Bot) -> None:
    """Register localized Telegram '/' command menus for users and admins."""
    commands_by_lang = {
        None: [
            BotCommand(command="start", description="Start DocuAI / Main Menu"),
            BotCommand(command="menu", description="Open Main Menu"),
            BotCommand(command="clear", description="Clear Chat Messages"),
            BotCommand(command="lang", description="Change Language (UZ / EN / RU)"),
            BotCommand(command="plans", description="Tariff Plans (FREE & PRO $1)"),
            BotCommand(command="stats", description="My Usage Statistics"),
            BotCommand(command="cancel", description="Cancel Current Operation"),
            BotCommand(command="help", description="Help & Guide"),
        ],
        "uz": [
            BotCommand(command="start", description="Botni boshlash / Asosiy menyu"),
            BotCommand(command="menu", description="Asosiy menyuni ochish"),
            BotCommand(command="clear", description="Chatdagi xabarlarni tozalash"),
            BotCommand(command="lang", description="Tilni o'zgartirish (UZ / EN / RU)"),
            BotCommand(command="plans", description="Tarif rejalari (FREE va PRO $1)"),
            BotCommand(command="stats", description="Foydalanish statistikam"),
            BotCommand(command="cancel", description="Joriy amalni bekor qilish"),
            BotCommand(command="help", description="Yordam va qo'llanma"),
        ],
        "ru": [
            BotCommand(command="start", description="Запустить DocuAI / Главное меню"),
            BotCommand(command="menu", description="Открыть главное меню"),
            BotCommand(command="clear", description="Очистить сообщения в чате"),
            BotCommand(command="lang", description="Сменить язык (UZ / EN / RU)"),
            BotCommand(command="plans", description="Тарифные планы (FREE и PRO $1)"),
            BotCommand(command="stats", description="Моя статистика"),
            BotCommand(command="cancel", description="Отменить текущую операцию"),
            BotCommand(command="help", description="Помощь и справка"),
        ],
    }

    for lang_code, cmds in commands_by_lang.items():
        await bot.set_my_commands(
            cmds,
            scope=BotCommandScopeDefault(),
            language_code=lang_code,
        )

    admin_cmds = commands_by_lang[None] + [
        BotCommand(command="broadcast", description="Admin: Broadcast announcement"),
    ]
    for admin_id in get_settings().admin_ids_list:
        try:
            await bot.set_my_commands(
                admin_cmds,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception as exc:
            logger.debug("admin_commands_register_skipped", admin_id=admin_id, error=str(exc))


async def run_bot() -> None:
    """Initialize DB, seed plans, and start Telegram long-polling."""
    setup_logging()
    await init_db()
    async with get_session() as session:
        await seed_defaults(session)

    bot = create_bot()
    dp = create_dispatcher()
    await register_bot_commands(bot)
    cleanup_task = asyncio.create_task(_periodic_cleanup_loop())
    logger.info("docuai_bot_starting")

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        cleanup_task.cancel()
        await bot.session.close()
        await close_db()
        logger.info("docuai_bot_stopped")


if __name__ == "__main__":
    asyncio.run(run_bot())
