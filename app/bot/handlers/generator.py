"""Document Generator Telegram handlers (DOCX & PDF delivery)."""

from __future__ import annotations

import shutil
import time

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menus import (
    back_main_kb,
    cancel_kb,
    file_download_only_kb,
    file_result_kb,
    generator_format_kb,
    generator_menu_kb,
    quota_upgrade_kb,
)
from app.bot.states import GeneratorStates
from app.bot.utils import cleanup_action_messages, register_output_file, smart_edit
from app.core.exceptions import AIUnavailableError, QuotaExceededError
from app.core.i18n import t
from app.core.security import create_temp_workdir, safe_user_error
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.usage_repo import UsageRepository
from app.services.generator.service import DOCUMENT_TYPES, DocumentGeneratorService

router = Router(name="generator")


@router.callback_query(F.data == "menu:generator")
async def cb_generator_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await callback.message.edit_text(
        t("generator.title", lang), reply_markup=generator_menu_kb(lang)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("gen:"))
async def cb_generator_type(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    doc_type = callback.data.split(":", 1)[1]
    if doc_type not in DOCUMENT_TYPES:
        await callback.answer("Unknown document type", show_alert=True)
        return
    await state.set_state(GeneratorStates.waiting_details)
    label = t(f"generator.{doc_type}", lang)
    msg = await smart_edit(
        callback,
        t("generator.details_prompt", lang, doc_type=label),
        reply_markup=cancel_kb(lang),
    )
    await state.update_data(gen_doc_type=doc_type, prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(GeneratorStates.waiting_details, F.text)
async def handle_generator_details(
    message: Message, state: FSMContext, lang: str
) -> None:
    prompt = await message.answer(
        t("generator.choose_format", lang), reply_markup=generator_format_kb(lang)
    )
    await state.update_data(
        gen_details=message.text or "",
        input_msg_ids=[message.message_id],
        prompt_msg_id=prompt.message_id,
    )
    await state.set_state(GeneratorStates.waiting_format)


@router.callback_query(GeneratorStates.waiting_format, F.data.startswith("gen_fmt:"))
async def cb_generator_execute(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    fmt = callback.data.split(":", 1)[1]
    if fmt not in ("both", "docx", "pdf"):
        await callback.answer("Invalid format", show_alert=True)
        return
    data = await state.get_data()
    doc_type = data.get("gen_doc_type", "report")
    details = (data.get("gen_details", "") or "")[:8000]

    usage_repo = UsageRepository(session)
    await callback.answer()
    status_msg = await callback.message.edit_text(t("generator.generating", lang))
    workdir = create_temp_workdir(f"gen_{doc_type}_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await bot.send_chat_action(callback.message.chat.id, ChatAction.UPLOAD_DOCUMENT)

        result = await DocumentGeneratorService().generate(
            doc_type=doc_type,
            user_details=details,
            output_dir=workdir,
            output_format=fmt,
            lang=lang,
        )
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "generate", doc_type,
            ai_provider=result.provider, tokens_used=result.tokens_used, duration_ms=ms,
        )
        await status_msg.delete()

        if result.docx_path:
            fname = f"DocuAI_{doc_type}.docx"
            docx_doc, saved = await register_output_file(
                session, db_user, result.docx_path, fname, "generated"
            )
            rm = (
                file_result_kb(docx_doc.id, lang)
                if not result.pdf_path
                else file_download_only_kb(docx_doc.id, lang)
            )
            await callback.message.answer_document(
                FSInputFile(saved, filename=fname),
                caption=t("common.done", lang) if not result.pdf_path else None,
                reply_markup=rm,
            )

        if result.pdf_path:
            fname = f"DocuAI_{doc_type}.pdf"
            pdf_doc, saved = await register_output_file(
                session, db_user, result.pdf_path, fname, "generated"
            )
            await callback.message.answer_document(
                FSInputFile(saved, filename=fname),
                caption=t("common.done", lang),
                reply_markup=file_result_kb(pdf_doc.id, lang),
            )

        await cleanup_action_messages(
            bot,
            callback.message.chat.id,
            state,
            extra_msg_ids=[status_msg.message_id],
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "generate", doc_type, success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except Exception as exc:
        await usage_repo.log(db_user.id, "generate", doc_type, success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
