"""Unified single-container runner: FastAPI (Admin + Health) and the Telegram Bot together.

Webhook mode is used when a public URL is known (WEBHOOK_BASE_URL, or RENDER_EXTERNAL_URL on
Render). It lets free hosts that sleep on idle wake up when Telegram delivers an update.
Otherwise the bot falls back to long polling.
"""

from __future__ import annotations

import asyncio
import hmac
import os

import uvicorn
from aiogram.types import Update
from fastapi import Request, Response

from app.api.main import app as fastapi_app
from app.bot.main import (
    _periodic_cleanup_loop,
    create_bot,
    create_dispatcher,
    register_bot_commands,
)
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session, init_db

logger = get_logger(__name__)

WEBHOOK_PATH = "/telegram/webhook"
MAX_UPDATE_BYTES = 1_000_000
# Free hosts have ~512 MB RAM: cap concurrent update processing (LibreOffice/OCR are heavy).
MAX_CONCURRENT_UPDATES = int(os.environ.get("MAX_CONCURRENT_UPDATES", "4"))
MAX_PENDING_WEBHOOK_TASKS = MAX_CONCURRENT_UPDATES * 16


async def main() -> None:
    setup_logging()
    settings = get_settings()
    await init_db()
    async with get_session() as session:
        await seed_defaults(session)

    bot = create_bot()
    dp = create_dispatcher()
    await register_bot_commands(bot)
    allowed_updates = dp.resolve_used_update_types()

    base_url = settings.public_base_url
    use_webhook = bool(base_url)
    secret = settings.telegram_webhook_secret
    background: set[asyncio.Task] = set()
    update_slots = asyncio.Semaphore(MAX_CONCURRENT_UPDATES)

    async def process_update(update: Update) -> None:
        async with update_slots:
            try:
                await dp.feed_update(bot, update)
            except Exception:
                logger.exception("webhook_update_failed", update_id=update.update_id)

    if use_webhook:

        @fastapi_app.post(WEBHOOK_PATH, include_in_schema=False)
        async def telegram_webhook(request: Request) -> Response:
            token = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if not hmac.compare_digest(token, secret):
                return Response(status_code=403)
            content_length = request.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > MAX_UPDATE_BYTES:
                        return Response(status_code=413)
                except ValueError:
                    return Response(status_code=400)
            if len(background) >= MAX_PENDING_WEBHOOK_TASKS:
                logger.warning("webhook_queue_saturated", pending=len(background))
                return Response(status_code=503)
            body = await request.body()
            if len(body) > MAX_UPDATE_BYTES:
                return Response(status_code=413)
            try:
                update = Update.model_validate_json(body, context={"bot": bot})
            except Exception:
                return Response(status_code=400)
            # Acknowledge immediately; long AI/conversion jobs must not trigger Telegram retries.
            task = asyncio.create_task(process_update(update))
            background.add(task)
            task.add_done_callback(background.discard)
            return Response(status_code=200)

        await bot.set_webhook(
            url=f"{base_url}{WEBHOOK_PATH}",
            secret_token=secret,
            allowed_updates=allowed_updates,
        )
    else:
        await bot.delete_webhook(drop_pending_updates=False)

    port = int(os.environ.get("PORT", os.environ.get("API_PORT", "8000")))
    server = uvicorn.Server(
        uvicorn.Config(app=fastapi_app, host="0.0.0.0", port=port, log_level="info", proxy_headers=True)
    )

    cleanup_task = asyncio.create_task(_periodic_cleanup_loop())
    tasks = [asyncio.create_task(server.serve())]
    if not use_webhook:
        tasks.append(asyncio.create_task(dp.start_polling(bot, allowed_updates=allowed_updates)))

    logger.info("docuai_unified_server_started", port=port, mode="webhook" if use_webhook else "polling")

    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc:
                raise exc
    finally:
        cleanup_task.cancel()
        # Webhook stays registered so Telegram can wake the service after an idle sleep.
        await bot.session.close()
        await close_db()


if __name__ == "__main__":
    asyncio.run(main())
