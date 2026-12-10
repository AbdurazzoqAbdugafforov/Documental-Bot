"""Unified single-container runner: runs FastAPI (Admin + Health) and Telegram Bot together.

Ideal for free single-container cloud tiers (Render, Koyeb, Railway, Fly.io).
"""

from __future__ import annotations

import asyncio
import os

import uvicorn

from app.api.main import app as fastapi_app
from app.bot.main import (
    _periodic_cleanup_loop,
    create_bot,
    create_dispatcher,
    register_bot_commands,
)
from app.core.logging import get_logger, setup_logging
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session, init_db

logger = get_logger(__name__)


async def main() -> None:
    setup_logging()
    await init_db()
    async with get_session() as session:
        await seed_defaults(session)

    port = int(os.environ.get("PORT", os.environ.get("API_PORT", "8000")))
    config = uvicorn.Config(
        app=fastapi_app,
        host="0.0.0.0",
        port=port,
        log_level="info",
    )
    server = uvicorn.Server(config)

    bot = create_bot()
    dp = create_dispatcher()
    await register_bot_commands(bot)

    cleanup_task = asyncio.create_task(_periodic_cleanup_loop())
    api_task = asyncio.create_task(server.serve())
    bot_task = asyncio.create_task(
        dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    )

    logger.info("docuai_unified_server_started", port=port)

    try:
        done, pending = await asyncio.wait(
            [api_task, bot_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc:
                raise exc
    finally:
        cleanup_task.cancel()
        await bot.session.close()
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
