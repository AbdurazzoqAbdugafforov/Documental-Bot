"""OCR Scanner Telegram handlers."""

from __future__ import annotations

import asyncio
import html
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
    ocr_lang_kb,
    ocr_menu_kb,
    quota_upgrade_kb,
)
from app.bot.states import OCRStates
from app.bot.utils import (
    cleanup_action_messages,
    download_telegram_file,
    register_output_file,
    register_text_output,
    send_long_text,
    smart_edit,
)
from app.core.exceptions import ExternalDependencyError, QuotaExceededError, ValidationError
from app.core.i18n import t
from app.core.security import create_temp_workdir, safe_user_error
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.usage_repo import UsageRepository
from app.services.ocr.service import IMAGE_EXTENSIONS, OCRService

router = Router(name="ocr")


@router.callback_query(F.data == "menu:ocr")
async def cb_ocr_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await callback.message.edit_text(t("ocr.title", lang), reply_markup=ocr_menu_kb(lang))
    await callback.answer()


_VALID_OCR_MODES = {"img_to_text", "pdf_to_text", "img_to_docx", "table_extract"}
_VALID_OCR_LANGS = {"all", "uz", "en", "ru"}


@router.callback_query(F.data.startswith("ocr:"))
async def cb_ocr_mode(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    mode = callback.data.split(":", 1)[1]
    if mode not in _VALID_OCR_MODES:
        await callback.answer("Invalid OCR mode", show_alert=True)
        return
    await state.update_data(ocr_mode=mode)
    await callback.message.edit_text(t("ocr.choose_lang", lang), reply_markup=ocr_lang_kb(lang))
    await callback.answer()


@router.callback_query(F.data.startswith("ocr_lang:"))
async def cb_ocr_lang(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    ocr_lang = callback.data.split(":", 1)[1]
    if ocr_lang not in _VALID_OCR_LANGS:
        await callback.answer("Invalid OCR language", show_alert=True)
        return
    data = await state.get_data()
    mode = data.get("ocr_mode", "img_to_text")
    await state.update_data(ocr_lang=ocr_lang)
    await state.set_state(OCRStates.waiting_file)

    prompt_key = "ocr.send_pdf" if mode == "pdf_to_text" else "ocr.send_image"
    msg = await smart_edit(callback, t(prompt_key, lang), reply_markup=cancel_kb(lang))
    await state.update_data(prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(OCRStates.waiting_file)
async def handle_ocr_file(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    mode = data.get("ocr_mode", "img_to_text")
    ocr_lang = data.get("ocr_lang", "all")
    allowed = {".pdf"} if mode == "pdf_to_text" else IMAGE_EXTENSIONS

    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("common.downloading", lang))
    workdir = create_temp_workdir("ocr_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        doc_rec, in_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions=allowed
        )
        await status_msg.edit_text(t("ocr.scanning", lang))
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)

        svc = OCRService()
        stem = Path(doc_rec.original_filename).stem

        if mode == "img_to_text":
            text = await asyncio.to_thread(svc.image_to_text, in_path, ocr_lang)
            await status_msg.delete()
            if not text:
                await message.answer(t("ocr.empty_result", lang), reply_markup=back_main_kb(lang))
            else:
                out_doc, _ = await register_text_output(
                    session, db_user, text, f"{stem}_ocr.txt", "ocr"
                )
                await send_long_text(
                    message, f"🔍 <b>OCR Result</b>\n\n{html.escape(text)}", file_result_kb(out_doc.id, lang)
                )
        elif mode == "pdf_to_text":
            text = await asyncio.to_thread(svc.scanned_pdf_to_text, in_path, ocr_lang)
            txt_path = workdir / f"{stem}_ocr.txt"
            txt_path.write_text(text or "", encoding="utf-8")
            await status_msg.delete()
            if not text:
                await message.answer(t("ocr.empty_result", lang), reply_markup=back_main_kb(lang))
            else:
                out_doc, saved = await register_output_file(
                    session, db_user, txt_path, f"{stem}_ocr.txt", "ocr"
                )
                await message.answer_document(
                    FSInputFile(saved, filename=f"{stem}_ocr.txt"),
                    caption=t("common.done", lang),
                    reply_markup=file_result_kb(out_doc.id, lang),
                )
        elif mode == "img_to_docx":
            out_path, text = await asyncio.to_thread(
                svc.image_to_docx, in_path, workdir / f"{stem}_ocr.docx", ocr_lang
            )
            out_doc, saved = await register_output_file(
                session, db_user, out_path, f"{stem}_ocr.docx", "ocr"
            )
            await status_msg.delete()
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}_ocr.docx"),
                caption=t("common.done", lang),
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif mode == "table_extract":
            rows, out_xlsx = await asyncio.to_thread(
                svc.extract_table_from_image, in_path, workdir / f"{stem}_table.xlsx", ocr_lang
            )
            await status_msg.delete()
            if not rows:
                await message.answer(t("ocr.empty_result", lang), reply_markup=back_main_kb(lang))
            else:
                out_doc, saved = await register_output_file(
                    session, db_user, out_xlsx, f"{stem}_table.xlsx", "ocr"
                )
                await message.answer_document(
                    FSInputFile(saved, filename=f"{stem}_table.xlsx"),
                    caption=f"✅ Extracted {len(rows)} row(s).",
                    reply_markup=file_result_kb(out_doc.id, lang),
                )

        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "ocr", mode, duration_ms=ms)
        await cleanup_action_messages(
            bot,
            message.chat.id,
            state,
            extra_msg_ids=[message.message_id],
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_doc_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except ExternalDependencyError as exc:
        await usage_repo.log(db_user.id, "ocr", mode, success=False, error_message=str(exc))
        await status_msg.edit_text(f"⚠️ {safe_user_error(exc)}", reply_markup=back_main_kb(lang))
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "ocr", mode, success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
