"""Start, navigation, language, My Files, Usage Stats, Settings, Help, and Admin summary handlers."""

from __future__ import annotations

import asyncio
import html
import uuid
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.filters.admin import IsAdminFilter
from app.bot.keyboards.menus import (
    back_main_kb,
    language_kb,
    main_menu_kb,
    my_files_kb,
    plans_info_kb,
    settings_kb,
    upcoming_menu_kb,
)
from app.bot.utils import clear_chat_messages, safe_delete, send_single_menu, smart_edit
from app.core.exceptions import SecurityError
from app.core.i18n import LANGUAGE_LABELS, t
from app.core.security import ensure_within_storage
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.admin_repo import AdminRepository
from app.database.repositories.document_repo import DocumentRepository
from app.database.repositories.subscription_repo import SubscriptionRepository
from app.database.repositories.usage_repo import AI_ACTION_TYPES, DOC_ACTION_TYPES, UsageRepository
from app.database.repositories.user_repo import UserRepository

router = Router(name="start_and_navigation")


ONBOARDING_LANG_PROMPT = (
    "👋 <b>DocuAI</b>\n\n"
    "🇺🇿 Iltimos, tilni tanlang:\n"
    "🇬🇧 Please choose your language:\n"
    "🇷🇺 Пожалуйста, выберите язык:"
)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    state: FSMContext,
    db_user: User,
    lang: str,
    is_new_user: bool = False,
) -> None:
    data = await state.get_data()
    prev_id = data.get("last_bot_msg_id")
    await state.clear()
    if prev_id and message.bot:
        await safe_delete(message.bot, message.chat.id, prev_id)
    if is_new_user:
        sent = await message.answer(
            ONBOARDING_LANG_PROMPT,
            reply_markup=language_kb(onboarding=True),
        )
        await state.update_data(last_bot_msg_id=sent.message_id)
        return
    sent = await message.answer(
        t("welcome", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=sent.message_id)


@router.callback_query(F.data.startswith("onboard_lang:"))
async def cb_onboard_lang(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
) -> None:
    new_lang = callback.data.split(":", 1)[1]
    if new_lang not in ("uz", "en", "ru"):
        await callback.answer("Invalid language", show_alert=True)
        return
    await UserRepository(session).update_language(db_user, new_lang)
    msg = await smart_edit(
        callback,
        t("language_updated", new_lang) + "\n\n" + t("welcome", new_lang),
        reply_markup=main_menu_kb(new_lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=msg.message_id)
    await callback.answer()


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext, db_user: User, lang: str) -> None:
    data = await state.get_data()
    prev_id = data.get("last_bot_msg_id")
    await state.clear()
    if prev_id and message.bot:
        await safe_delete(message.bot, message.chat.id, prev_id)
    sent = await message.answer(
        t("main_menu_title", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=sent.message_id)


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, db_user: User, lang: str) -> None:
    data = await state.get_data()
    prev_id = data.get("last_bot_msg_id")
    prompt_id = data.get("prompt_msg_id")
    await state.clear()
    if message.bot:
        await safe_delete(message.bot, message.chat.id, prev_id)
        await safe_delete(message.bot, message.chat.id, prompt_id)
        await safe_delete(message.bot, message.chat.id, message.message_id)
    sent = await message.answer(
        t("common.cancelled", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=sent.message_id)


@router.message(Command("clear"))
async def cmd_clear(message: Message, state: FSMContext, db_user: User, lang: str) -> None:
    """Clear recent messages in the chat and show a single clean main menu."""
    await state.clear()
    if message.bot:
        await clear_chat_messages(
            message.bot,
            chat_id=message.chat.id,
            up_to_message_id=message.message_id,
            max_lookback=100,
        )
    sent = await message.answer(
        t("main_menu_title", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=sent.message_id)


@router.callback_query(F.data == "action:cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext, db_user: User, lang: str) -> None:
    await state.clear()
    msg = await smart_edit(
        callback,
        t("common.cancelled", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=msg.message_id)
    await callback.answer()


@router.callback_query(F.data == "menu:main")
async def cb_main_menu(callback: CallbackQuery, state: FSMContext, db_user: User, lang: str) -> None:
    await state.clear()
    msg = await smart_edit(
        callback,
        t("main_menu_title", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
    await state.update_data(last_bot_msg_id=msg.message_id)
    await callback.answer()


# ------------------------------------------------------------------
# Language selection
# ------------------------------------------------------------------
@router.message(Command("lang"))
async def cmd_lang(message: Message, lang: str) -> None:
    await message.answer(t("choose_language", lang), reply_markup=language_kb())


@router.callback_query(F.data == "settings:lang")
async def cb_settings_lang(callback: CallbackQuery, lang: str) -> None:
    await callback.message.edit_text(t("choose_language", lang), reply_markup=language_kb())
    await callback.answer()


@router.callback_query(F.data.startswith("lang:"))
async def cb_set_lang(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
) -> None:
    new_lang = callback.data.split(":", 1)[1]
    if new_lang not in ("uz", "en", "ru"):
        await callback.answer("Invalid language", show_alert=True)
        return
    await UserRepository(session).update_language(db_user, new_lang)
    await callback.message.edit_text(
        t("language_updated", new_lang) + "\n\n" + t("main_menu_title", new_lang),
        reply_markup=main_menu_kb(new_lang, is_admin=db_user.is_admin),
    )
    await callback.answer()


# ------------------------------------------------------------------
# Help
# ------------------------------------------------------------------
@router.message(Command("help"))
async def cmd_help(message: Message, lang: str) -> None:
    await message.answer(t("help.text", lang), reply_markup=back_main_kb(lang))


@router.callback_query(F.data == "menu:help")
async def cb_help(callback: CallbackQuery, lang: str) -> None:
    await callback.message.edit_text(t("help.text", lang), reply_markup=back_main_kb(lang))
    await callback.answer()


# ------------------------------------------------------------------
# Usage Statistics
# ------------------------------------------------------------------
async def _format_stats_text(session: AsyncSession, db_user: User, user_plan: Plan, lang: str) -> str:
    usage_repo = UsageRepository(session)
    doc_repo = DocumentRepository(session)
    ai_today = await usage_repo.count_today(db_user.id, AI_ACTION_TYPES)
    doc_today = await usage_repo.count_today(db_user.id, DOC_ACTION_TYPES)
    total_files = await doc_repo.count_user_documents(db_user.id)
    total_ops = await usage_repo.count_user_total(db_user.id)
    joined = db_user.created_at.strftime("%Y-%m-%d") if db_user.created_at else "-"
    return t(
        "stats.title",
        lang,
        name=html.escape(db_user.display_name),
        plan=user_plan.code,
        joined=joined,
        ai_today=ai_today,
        ai_limit=user_plan.daily_ai_limit,
        doc_today=doc_today,
        doc_limit=user_plan.daily_doc_limit,
        max_size=user_plan.max_file_size_mb,
        max_pages=user_plan.max_pages_per_doc,
        total_files=total_files,
        total_ops=total_ops,
    )


@router.message(Command("stats"))
async def cmd_stats(
    message: Message, session: AsyncSession, db_user: User, user_plan: Plan, lang: str
) -> None:
    text = await _format_stats_text(session, db_user, user_plan, lang)
    await message.answer(text, reply_markup=back_main_kb(lang))


@router.callback_query(F.data == "menu:stats")
async def cb_stats(
    callback: CallbackQuery, session: AsyncSession, db_user: User, user_plan: Plan, lang: str
) -> None:
    text = await _format_stats_text(session, db_user, user_plan, lang)
    await callback.message.edit_text(
        text, reply_markup=plans_info_kb(lang, is_pro=(user_plan.code == "PRO"))
    )
    await callback.answer()


# ------------------------------------------------------------------
# Upcoming Features & Plans (Will be added soon)
# ------------------------------------------------------------------
@router.callback_query(F.data == "menu:upcoming")
async def cb_upcoming_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    msg = await smart_edit(
        callback,
        t("upcoming.title", lang),
        reply_markup=upcoming_menu_kb(lang),
    )
    await state.update_data(last_bot_msg_id=msg.message_id)
    await callback.answer()


@router.callback_query(F.data.startswith("soon:"))
async def cb_coming_soon(callback: CallbackQuery, lang: str) -> None:
    feature_key = callback.data.split(":", 1)[1]
    feature_label = t(f"upcoming.{feature_key}", lang)
    if feature_label == f"upcoming.{feature_key}":
        feature_label = feature_key.replace("_", " ").title()
    await callback.answer(
        t("upcoming.soon_alert", lang, feature=feature_label),
        show_alert=True,
    )


# ------------------------------------------------------------------
# Settings & Plans
# ------------------------------------------------------------------
@router.callback_query(F.data == "menu:settings")
async def cb_settings(callback: CallbackQuery, user_plan: Plan, lang: str) -> None:
    await callback.message.edit_text(
        t(
            "settings.title",
            lang,
            lang=LANGUAGE_LABELS.get(lang, lang),
            plan=user_plan.code,
        ),
        reply_markup=settings_kb(lang),
    )
    await callback.answer()


async def _format_plans_text(session: AsyncSession, user_plan: Plan, lang: str) -> str:
    plans = {p.code: p for p in await SubscriptionRepository(session).list_plans()}
    free = plans.get("FREE")
    pro = plans.get("PRO")
    return t(
        "settings.plans_info",
        lang,
        current_plan=user_plan.code,
        free_ai=free.daily_ai_limit if free else 10,
        free_doc=free.daily_doc_limit if free else 15,
        free_mb=free.max_file_size_mb if free else 10,
        free_pages=free.max_pages_per_doc if free else 25,
        pro_ai=pro.daily_ai_limit if pro else 150,
        pro_doc=pro.daily_doc_limit if pro else 200,
        pro_mb=pro.max_file_size_mb if pro else 50,
        pro_pages=pro.max_pages_per_doc if pro else 300,
    )


@router.message(Command("plans"))
async def cmd_plans(
    message: Message, session: AsyncSession, user_plan: Plan, lang: str
) -> None:
    text = await _format_plans_text(session, user_plan, lang)
    await message.answer(
        text, reply_markup=plans_info_kb(lang, is_pro=(user_plan.code == "PRO"))
    )


@router.callback_query(F.data.in_({"settings:plans", "menu:plans"}))
async def cb_plans_info(
    callback: CallbackQuery, session: AsyncSession, user_plan: Plan, lang: str
) -> None:
    text = await _format_plans_text(session, user_plan, lang)
    await smart_edit(
        callback,
        text,
        reply_markup=plans_info_kb(lang, is_pro=(user_plan.code == "PRO")),
    )
    await callback.answer()


@router.callback_query(F.data == "plan:upgrade_pro")
async def cb_upgrade_pro(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    if user_plan.code == "PRO":
        await callback.answer(t("plans.already_pro_alert", lang), show_alert=True)
        return
    pro = await SubscriptionRepository(session).get_plan_by_code("PRO")
    text = t(
        "plans.upgrade_info",
        lang,
        pro_ai=pro.daily_ai_limit if pro else 150,
        pro_doc=pro.daily_doc_limit if pro else 200,
        pro_mb=pro.max_file_size_mb if pro else 50,
        pro_pages=pro.max_pages_per_doc if pro else 300,
        telegram_id=db_user.telegram_id,
    )
    await smart_edit(callback, text, reply_markup=back_main_kb(lang))
    await callback.answer()


@router.callback_query(F.data == "plan:already_pro")
async def cb_already_pro(callback: CallbackQuery, lang: str) -> None:
    await callback.answer(t("plans.already_pro_alert", lang), show_alert=True)


# ------------------------------------------------------------------
# My Files (Ownership-protected download & delete)
# ------------------------------------------------------------------
@router.callback_query(F.data == "menu:my_files")
async def cb_my_files(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    max_list = 25 if user_plan.code == "PRO" else 10
    docs = await DocumentRepository(session).list_user_documents(db_user.id, limit=max_list)
    if not docs:
        await smart_edit(callback, t("my_files.empty", lang), reply_markup=back_main_kb(lang))
    else:
        await smart_edit(
            callback, t("my_files.title", lang), reply_markup=my_files_kb(docs, lang)
        )
    await callback.answer()


@router.callback_query(F.data.startswith("file_dl:"))
async def cb_download_file(
    callback: CallbackQuery, session: AsyncSession, db_user: User, lang: str
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    try:
        doc_id = uuid.UUID(raw_id)
        doc = await DocumentRepository(session).get_owned_document(doc_id, db_user.id)
    except (ValueError, SecurityError):
        await callback.answer(t("my_files.not_found", lang), show_alert=True)
        return

    if doc is None or not Path(doc.file_path).exists():
        await callback.answer(t("my_files.not_found", lang), show_alert=True)
        return

    safe_name = html.escape(doc.original_filename)
    await callback.answer("⬇️")
    if callback.bot and callback.message:
        await callback.bot.send_chat_action(callback.message.chat.id, ChatAction.UPLOAD_DOCUMENT)
    await callback.message.answer_document(
        FSInputFile(doc.file_path, filename=doc.original_filename),
        caption=f"📥 <b>{safe_name}</b>",
    )


@router.callback_query(F.data.startswith("file_del:"))
async def cb_delete_file(
    callback: CallbackQuery, session: AsyncSession, db_user: User, lang: str
) -> None:
    raw_id = callback.data.split(":", 1)[1]
    try:
        doc_id = uuid.UUID(raw_id)
        deleted = await DocumentRepository(session).delete_owned_document(doc_id, db_user.id)
    except (ValueError, SecurityError):
        await callback.answer(t("my_files.not_found", lang), show_alert=True)
        return

    if not deleted:
        await callback.answer(t("my_files.not_found", lang), show_alert=True)
        return

    docs = await DocumentRepository(session).list_user_documents(db_user.id, limit=15)
    if not docs:
        await callback.message.edit_text(t("my_files.empty", lang), reply_markup=back_main_kb(lang))
    else:
        await callback.message.edit_text(
            t("my_files.title", lang), reply_markup=my_files_kb(docs, lang)
        )
    await callback.answer(t("my_files.deleted", lang))


# ------------------------------------------------------------------
# Admin Panel (Telegram summary + broadcast command)
# ------------------------------------------------------------------
@router.callback_query(F.data == "menu:admin", IsAdminFilter())
async def cb_admin_panel(
    callback: CallbackQuery, session: AsyncSession, lang: str
) -> None:
    user_repo = UserRepository(session)
    doc_repo = DocumentRepository(session)
    usage_repo = UsageRepository(session)
    sub_repo = SubscriptionRepository(session)

    total_users = await user_repo.count_total()
    active_users = await user_repo.count_active_since(24)
    new_today = await user_repo.count_registered_today()
    total_files = await doc_repo.count_total_documents()
    ai_total = await usage_repo.count_total_ai_requests()
    errors_24h = await usage_repo.count_recent_errors(24)
    breakdown = await sub_repo.subscription_breakdown()
    plans_summary = "\n".join(f"• {k}: <b>{v}</b>" for k, v in breakdown.items()) or "• No active subscriptions"

    await callback.message.edit_text(
        t(
            "admin.title",
            lang,
            total_users=total_users,
            active_users=active_users,
            new_today=new_today,
            total_files=total_files,
            ai_total=ai_total,
            errors_24h=errors_24h,
            plans_summary=plans_summary,
        ),
        reply_markup=back_main_kb(lang),
    )
    await callback.answer()


@router.message(Command("broadcast"), IsAdminFilter())
async def cmd_broadcast(
    message: Message, bot: Bot, session: AsyncSession, db_user: User
) -> None:
    """Admin command: /broadcast <message text>"""
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer("Usage: <code>/broadcast Your announcement text</code>")
        return

    body = parts[1].strip()
    admin_repo = AdminRepository(session)
    ann = await admin_repo.create_announcement(
        title="Telegram Broadcast",
        message=body,
        created_by_user_id=db_user.id,
    )
    safe_body = html.escape(body)
    users = await UserRepository(session).list_all_for_broadcast()
    sent = 0
    for u in users:
        try:
            await bot.send_message(u.telegram_id, f"📢 <b>DocuAI Announcement</b>\n\n{safe_body}")
            sent += 1
            await asyncio.sleep(0.05)  # Respect Telegram flood limits (~20 msg/s)
        except Exception:
            continue
    await admin_repo.mark_announcement_sent(ann.id, sent)
    await message.answer(f"✅ Broadcast delivered to <b>{sent}</b> user(s).")


fallback_router = Router(name="fallback")


@fallback_router.message()
async def handle_fallback_message(
    message: Message, state: FSMContext, db_user: User, lang: str
) -> None:
    """Guide users back to the main menu without spamming duplicate menu messages."""
    await send_single_menu(
        message,
        state,
        t("main_menu_title", lang),
        reply_markup=main_menu_kb(lang, is_admin=db_user.is_admin),
    )
