"""AI Translator Telegram handlers (Text & Structured Documents)."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menus import (
    back_main_kb,
    cancel_kb,
    file_result_kb,
    quota_upgrade_kb,
    target_language_kb,
    translator_menu_kb,
    translator_pages_kb,
)
from app.bot.states import TranslatorStates
from app.bot.utils import (
    cleanup_action_messages,
    download_telegram_file,
    register_output_file,
    send_long_text,
    smart_edit,
)
from app.core.exceptions import AIUnavailableError, QuotaExceededError, ValidationError
from app.core.i18n import t
from app.core.security import create_temp_workdir, safe_user_error
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.usage_repo import UsageRepository
from app.services.translator.service import TARGET_LANGUAGES, TranslatorService

router = Router(name="translator")


@router.callback_query(F.data == "menu:translator")
async def cb_translator_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await callback.message.edit_text(
        t("translator.title", lang), reply_markup=translator_menu_kb(lang)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("trans_mode:"))
async def cb_translator_mode(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    mode = callback.data.split(":", 1)[1]
    if mode not in ("text", "doc"):
        await callback.answer("Invalid mode", show_alert=True)
        return
    await state.update_data(trans_mode=mode)
    await callback.message.edit_text(
        t("translator.choose_target", lang), reply_markup=target_language_kb(lang)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("trans_lang:"))
async def cb_translator_target(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    target = callback.data.split(":", 1)[1]
    if target not in TARGET_LANGUAGES:
        await callback.answer("Unsupported language", show_alert=True)
        return
    data = await state.get_data()
    mode = data.get("trans_mode", "text")
    target_name = TranslatorService.resolve_language_name(target)
    await state.update_data(trans_target=target)

    if mode == "text":
        await state.set_state(TranslatorStates.waiting_text)
        msg = await smart_edit(
            callback,
            t("translator.send_text", lang, target=target_name),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(prompt_msg_id=msg.message_id)
    else:
        await state.set_state(TranslatorStates.waiting_doc)
        msg = await smart_edit(
            callback,
            t("translator.send_doc", lang, target=target_name),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(TranslatorStates.waiting_text, F.text)
async def handle_translate_text(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    target = data.get("trans_target", "en")
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("translator.translating", lang))
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        resp = await TranslatorService().translate_text(message.text or "", target_language=target)
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "translate", f"text_{target}",
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        await status_msg.delete()
        await send_long_text(message, resp.content, reply_markup=back_main_kb(lang))
        await cleanup_action_messages(
            bot, message.chat.id, state, extra_msg_ids=[message.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "translate", "text", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except Exception as exc:
        await usage_repo.log(db_user.id, "translate", "text", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()


@router.message(TranslatorStates.waiting_doc, F.document)
async def handle_translate_doc_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    status_msg = await message.answer(t("common.downloading", lang))
    try:
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".docx", ".pdf", ".txt"}
        )
        await state.update_data(
            trans_doc_path=str(file_path),
            trans_doc_name=doc_rec.original_filename,
            input_msg_ids=[message.message_id],
        )
        if file_path.suffix.lower() == ".pdf":
            await state.set_state(TranslatorStates.waiting_pdf_pages)
            await status_msg.edit_text(
                t("translator.pages_prompt", lang), reply_markup=translator_pages_kb(lang)
            )
            return

        await _run_document_translation(
            message, status_msg, bot, state, session, db_user, user_plan, lang, pages_spec=None
        )
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=str(exc)), reply_markup=cancel_kb(lang))


@router.callback_query(F.data == "trans_pages:all")
async def cb_translate_all_pages(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    await callback.answer()
    status_msg = await callback.message.edit_text(t("translator.translating", lang))
    await _run_document_translation(
        callback.message, status_msg, bot, state, session, db_user, user_plan, lang, pages_spec="all"
    )


@router.message(TranslatorStates.waiting_pdf_pages, F.text)
async def handle_translate_selected_pages(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    status_msg = await message.answer(t("translator.translating", lang))
    await _run_document_translation(
        message, status_msg, bot, state, session, db_user, user_plan, lang, pages_spec=message.text
    )


async def _run_document_translation(
    message: Message,
    status_msg: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
    pages_spec: str | None,
) -> None:
    data = await state.get_data()
    in_path = Path(data["trans_doc_path"])
    orig_name = data.get("trans_doc_name", in_path.name)
    target = data.get("trans_target", "en")

    usage_repo = UsageRepository(session)
    workdir = create_temp_workdir("trans_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await status_msg.edit_text(t("translator.translating", lang))
        await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_DOCUMENT)

        out_path, provider, tokens = await TranslatorService().translate_document(
            in_path, target_language=target, output_dir=workdir, pages_spec=pages_spec
        )
        friendly = f"{Path(orig_name).stem}_{target}{out_path.suffix}"
        out_doc, saved = await register_output_file(session, db_user, out_path, friendly, "translated")

        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "translate", f"doc_{target}",
            ai_provider=provider, tokens_used=tokens, duration_ms=ms,
        )
        await message.answer_document(
            FSInputFile(saved, filename=friendly),
            caption=t("common.done", lang),
            reply_markup=file_result_kb(out_doc.id, lang),
        )
        await cleanup_action_messages(
            bot, message.chat.id, state, extra_msg_ids=[status_msg.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "translate", "doc", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(safe_user_error(exc), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "translate", "doc", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
