"""File Converter & PDF Tools Telegram handlers (works 100% independently of AI)."""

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
    converter_menu_kb,
    file_download_only_kb,
    file_result_kb,
    merge_action_kb,
    quota_upgrade_kb,
    rotate_angle_kb,
)
from app.bot.states import ConverterStates
from app.bot.utils import (
    cleanup_action_messages,
    clear_tracked_prompt,
    download_telegram_file,
    register_output_file,
    safe_delete,
    smart_edit,
    zip_files,
)
from app.core.exceptions import QuotaExceededError, ValidationError
from app.core.i18n import t
from app.core.security import create_temp_workdir, safe_user_error
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.usage_repo import UsageRepository
from app.services.converter.service import ConverterService

router = Router(name="converter")

_SINGLE_FILE_EXPECTATIONS: dict[str, tuple[str, set[str]]] = {
    "pdf_to_docx": ("PDF", {".pdf"}),
    "docx_to_pdf": ("DOCX", {".docx"}),
    "pdf_to_jpg": ("PDF", {".pdf"}),
    "jpg_to_pdf": ("JPG / JPEG", {".jpg", ".jpeg"}),
    "png_to_pdf": ("PNG", {".png"}),
    "xlsx_to_pdf": ("XLSX", {".xlsx"}),
    "compress_pdf": ("PDF", {".pdf"}),
}


@router.callback_query(F.data == "menu:converter")
async def cb_converter_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await callback.message.edit_text(
        t("converter.title", lang), reply_markup=converter_menu_kb(lang)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("conv:"))
async def cb_converter_select(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    op = callback.data.split(":", 1)[1]
    if op == "merge_go":
        return  # handled separately

    if op in _SINGLE_FILE_EXPECTATIONS:
        expected_label, _ = _SINGLE_FILE_EXPECTATIONS[op]
        await state.set_state(ConverterStates.waiting_single_file)
        msg = await smart_edit(
            callback,
            t("converter.send_file", lang, expected=expected_label),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(conv_op=op, prompt_msg_id=msg.message_id)
    elif op == "merge_pdf":
        await state.set_state(ConverterStates.waiting_merge_files)
        msg = await smart_edit(
            callback,
            t("converter.merge_prompt", lang),
            reply_markup=merge_action_kb(lang),
        )
        await state.update_data(merge_paths=[], prompt_msg_id=msg.message_id)
    elif op == "split_pdf":
        await state.set_state(ConverterStates.waiting_split_file)
        msg = await smart_edit(
            callback,
            t("converter.send_file", lang, expected="PDF"),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(prompt_msg_id=msg.message_id)
    elif op == "extract_pages":
        await state.set_state(ConverterStates.waiting_extract_file)
        msg = await smart_edit(
            callback,
            t("converter.send_file", lang, expected="PDF"),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(prompt_msg_id=msg.message_id)
    elif op == "rotate_pdf":
        await state.set_state(ConverterStates.waiting_rotate_file)
        msg = await smart_edit(
            callback,
            t("converter.send_file", lang, expected="PDF"),
            reply_markup=cancel_kb(lang),
        )
        await state.update_data(prompt_msg_id=msg.message_id)
    await callback.answer()


# ------------------------------------------------------------------
# Single-file conversions
# ------------------------------------------------------------------
@router.message(ConverterStates.waiting_single_file)
async def handle_single_conversion(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    op = data.get("conv_op", "")
    if op not in _SINGLE_FILE_EXPECTATIONS:
        await state.clear()
        return

    _, allowed_exts = _SINGLE_FILE_EXPECTATIONS[op]
    usage_repo = UsageRepository(session)
    await clear_tracked_prompt(bot, message.chat.id, state)
    status_msg = await message.answer(t("common.downloading", lang))
    workdir = create_temp_workdir(f"conv_{op}_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        doc_rec, in_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions=allowed_exts
        )
        await status_msg.edit_text(t("converter.converting", lang))
        await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_DOCUMENT)

        svc = ConverterService()
        stem = Path(doc_rec.original_filename).stem
        caption = t("common.done", lang)

        if op == "pdf_to_docx":
            out_file = await asyncio.to_thread(svc.pdf_to_docx, in_path, workdir / f"{stem}.docx")
            out_doc, saved = await register_output_file(session, db_user, out_file, f"{stem}.docx")
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}.docx"),
                caption=caption,
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif op == "docx_to_pdf":
            out_file = await asyncio.to_thread(svc.docx_to_pdf, in_path, workdir / f"{stem}.pdf")
            out_doc, saved = await register_output_file(session, db_user, out_file, f"{stem}.pdf")
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}.pdf"),
                caption=caption,
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif op in ("jpg_to_pdf", "png_to_pdf"):
            out_file = await asyncio.to_thread(svc.image_to_pdf, in_path, workdir / f"{stem}.pdf")
            out_doc, saved = await register_output_file(session, db_user, out_file, f"{stem}.pdf")
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}.pdf"),
                caption=caption,
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif op == "xlsx_to_pdf":
            out_file = await asyncio.to_thread(svc.xlsx_to_pdf, in_path, workdir / f"{stem}.pdf")
            out_doc, saved = await register_output_file(session, db_user, out_file, f"{stem}.pdf")
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}.pdf"),
                caption=caption,
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif op == "compress_pdf":
            out_file, orig_b, new_b = await asyncio.to_thread(
                svc.compress_pdf, in_path, workdir / f"{stem}_compressed.pdf"
            )
            out_doc, saved = await register_output_file(session, db_user, out_file, f"{stem}_compressed.pdf")
            pct = max(0, int((1 - new_b / max(1, orig_b)) * 100))
            cap = f"✅ Compressed: {orig_b // 1024} KB → {new_b // 1024} KB (-{pct}%)"
            await message.answer_document(
                FSInputFile(saved, filename=f"{stem}_compressed.pdf"),
                caption=cap,
                reply_markup=file_result_kb(out_doc.id, lang),
            )
        elif op == "pdf_to_jpg":
            images = await asyncio.to_thread(svc.pdf_to_jpg, in_path, workdir)
            if len(images) <= 5:
                for idx, img_path in enumerate(images):
                    out_doc, saved = await register_output_file(session, db_user, img_path, img_path.name)
                    rm = (
                        file_result_kb(out_doc.id, lang)
                        if idx == len(images) - 1
                        else file_download_only_kb(out_doc.id, lang)
                    )
                    await message.answer_document(
                        FSInputFile(saved, filename=img_path.name), reply_markup=rm
                    )
            else:
                zpath = zip_files(images, workdir / f"{stem}_images.zip")
                out_doc, saved = await register_output_file(session, db_user, zpath, f"{stem}_images.zip")
                await message.answer_document(
                    FSInputFile(saved, filename=f"{stem}_images.zip"),
                    caption=f"✅ {len(images)} page(s) exported as JPG.",
                    reply_markup=file_result_kb(out_doc.id, lang),
                )

        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "convert", op, duration_ms=ms)
        await cleanup_action_messages(
            bot,
            message.chat.id,
            state,
            extra_msg_ids=[status_msg.message_id, message.message_id],
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_doc_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "convert", op, success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------------------------------------------
# Merge PDFs
# ------------------------------------------------------------------
@router.message(ConverterStates.waiting_merge_files, F.document)
async def handle_merge_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    paths = list(data.get("merge_paths", []))
    max_merge = 15 if user_plan.code == "PRO" else 3
    if len(paths) >= max_merge:
        await message.answer(
            t("common.error_batch_limit", lang, limit=max_merge, plan=user_plan.code),
            reply_markup=merge_action_kb(lang),
        )
        return
    try:
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        paths.append(str(file_path))
        input_ids = list(data.get("input_msg_ids", []))
        input_ids.append(message.message_id)
        prev_prompt = data.get("prompt_msg_id")
        if prev_prompt:
            await safe_delete(bot, message.chat.id, prev_prompt)
        sent = await message.answer(
            t("converter.merge_added", lang, name=html.escape(doc_rec.original_filename), count=len(paths)),
            reply_markup=merge_action_kb(lang),
        )
        await state.update_data(
            merge_paths=paths,
            input_msg_ids=input_ids,
            prompt_msg_id=sent.message_id,
        )
    except ValidationError as exc:
        await message.answer(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=merge_action_kb(lang))


@router.callback_query(F.data == "conv:merge_go")
async def cb_merge_execute(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    paths = [Path(p) for p in data.get("merge_paths", [])]
    if len(paths) < 2:
        await callback.answer(t("converter.merge_need_two", lang), show_alert=True)
        return

    usage_repo = UsageRepository(session)
    await callback.answer()
    status_msg = await callback.message.edit_text(t("converter.converting", lang))
    workdir = create_temp_workdir("merge_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        await bot.send_chat_action(callback.message.chat.id, ChatAction.UPLOAD_DOCUMENT)
        out = await asyncio.to_thread(
            ConverterService().merge_pdfs, paths, workdir / "merged.pdf"
        )
        out_doc, saved = await register_output_file(session, db_user, out, "DocuAI_merged.pdf")
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "convert", "merge_pdf", duration_ms=ms)
        await callback.message.answer_document(
            FSInputFile(saved, filename="DocuAI_merged.pdf"),
            caption=t("common.done", lang),
            reply_markup=file_result_kb(out_doc.id, lang),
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
            t("common.error_quota", lang, limit=user_plan.daily_doc_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except Exception as exc:
        await usage_repo.log(db_user.id, "convert", "merge_pdf", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------------------------------------------
# Split PDF
# ------------------------------------------------------------------
@router.message(ConverterStates.waiting_split_file, F.document)
async def handle_split_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    try:
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await clear_tracked_prompt(bot, message.chat.id, state)
        prompt = await message.answer(t("converter.split_prompt", lang), reply_markup=cancel_kb(lang))
        await state.update_data(
            split_path=str(file_path),
            split_name=doc_rec.original_filename,
            input_msg_ids=[message.message_id],
            prompt_msg_id=prompt.message_id,
        )
        await state.set_state(ConverterStates.waiting_split_ranges)
    except ValidationError as exc:
        await message.answer(t("common.error_invalid_file", lang, reason=str(exc)), reply_markup=cancel_kb(lang))


@router.message(ConverterStates.waiting_split_ranges, F.text)
async def handle_split_ranges(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    in_path = Path(data["split_path"])
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("converter.converting", lang))
    workdir = create_temp_workdir("split_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        parts = await asyncio.to_thread(
            ConverterService().split_pdf, in_path, message.text or "all", workdir
        )
        if len(parts) <= 5:
            for idx, p in enumerate(parts):
                out_doc, saved = await register_output_file(session, db_user, p, p.name)
                rm = (
                    file_result_kb(out_doc.id, lang)
                    if idx == len(parts) - 1
                    else file_download_only_kb(out_doc.id, lang)
                )
                await message.answer_document(FSInputFile(saved, filename=p.name), reply_markup=rm)
        else:
            zpath = zip_files(parts, workdir / f"{in_path.stem}_split.zip")
            out_doc, saved = await register_output_file(
                session, db_user, zpath, f"{in_path.stem}_split.zip"
            )
            await message.answer_document(
                FSInputFile(saved, filename=f"{in_path.stem}_split.zip"),
                caption=t("common.done", lang),
                reply_markup=file_result_kb(out_doc.id, lang),
            )

        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "convert", "split_pdf", duration_ms=ms)
        if message.bot:
            await cleanup_action_messages(
                message.bot,
                message.chat.id,
                state,
                extra_msg_ids=[status_msg.message_id, message.message_id],
            )
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(str(exc), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "convert", "split_pdf", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=str(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------------------------------------------
# Extract Pages
# ------------------------------------------------------------------
@router.message(ConverterStates.waiting_extract_file, F.document)
async def handle_extract_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    try:
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await clear_tracked_prompt(bot, message.chat.id, state)
        prompt = await message.answer(t("converter.extract_prompt", lang), reply_markup=cancel_kb(lang))
        await state.update_data(
            extract_path=str(file_path),
            extract_name=doc_rec.original_filename,
            input_msg_ids=[message.message_id],
            prompt_msg_id=prompt.message_id,
        )
        await state.set_state(ConverterStates.waiting_extract_pages)
    except ValidationError as exc:
        await message.answer(t("common.error_invalid_file", lang, reason=str(exc)), reply_markup=cancel_kb(lang))


@router.message(ConverterStates.waiting_extract_pages, F.text)
async def handle_extract_pages(
    message: Message,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    in_path = Path(data["extract_path"])
    stem = Path(data.get("extract_name", "extracted.pdf")).stem
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("converter.converting", lang))
    workdir = create_temp_workdir("extract_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        out = await asyncio.to_thread(
            ConverterService().extract_pages, in_path, message.text or "1", workdir / f"{stem}_pages.pdf"
        )
        out_doc, saved = await register_output_file(session, db_user, out, f"{stem}_pages.pdf")
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "convert", "extract_pages", duration_ms=ms)
        await message.answer_document(
            FSInputFile(saved, filename=f"{stem}_pages.pdf"),
            caption=t("common.done", lang),
            reply_markup=file_result_kb(out_doc.id, lang),
        )
        if message.bot:
            await cleanup_action_messages(
                message.bot,
                message.chat.id,
                state,
                extra_msg_ids=[status_msg.message_id, message.message_id],
            )
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(str(exc), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "convert", "extract_pages", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=str(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------------------------------------------
# Rotate PDF
# ------------------------------------------------------------------
@router.message(ConverterStates.waiting_rotate_file, F.document)
async def handle_rotate_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    try:
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await clear_tracked_prompt(bot, message.chat.id, state)
        prompt = await message.answer(t("converter.rotate_prompt", lang), reply_markup=rotate_angle_kb(lang))
        await state.update_data(
            rotate_path=str(file_path),
            rotate_name=doc_rec.original_filename,
            input_msg_ids=[message.message_id],
            prompt_msg_id=prompt.message_id,
        )
    except ValidationError as exc:
        await message.answer(t("common.error_invalid_file", lang, reason=str(exc)), reply_markup=cancel_kb(lang))


@router.callback_query(F.data.startswith("conv_rot:"))
async def cb_rotate_execute(
    callback: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    raw_angle = callback.data.split(":", 1)[1]
    if raw_angle not in ("90", "180", "270"):
        await callback.answer("Invalid rotation angle.", show_alert=True)
        return
    angle = int(raw_angle)
    data = await state.get_data()
    if "rotate_path" not in data:
        await callback.answer("Please upload a PDF first.", show_alert=True)
        return

    in_path = Path(data["rotate_path"])
    stem = Path(data.get("rotate_name", "rotated.pdf")).stem
    usage_repo = UsageRepository(session)
    await callback.answer()
    status_msg = await callback.message.edit_text(t("converter.converting", lang))
    workdir = create_temp_workdir("rotate_")
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=False)
        out = await asyncio.to_thread(
            ConverterService().rotate_pdf, in_path, angle, workdir / f"{stem}_rot{angle}.pdf"
        )
        out_doc, saved = await register_output_file(session, db_user, out, f"{stem}_rot{angle}.pdf")
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(db_user.id, "convert", "rotate_pdf", duration_ms=ms)
        await callback.message.answer_document(
            FSInputFile(saved, filename=f"{stem}_rot{angle}.pdf"),
            caption=f"✅ Rotated {angle}°",
            reply_markup=file_result_kb(out_doc.id, lang),
        )
        if callback.bot:
            await cleanup_action_messages(
                callback.bot,
                callback.message.chat.id,
                state,
                extra_msg_ids=[status_msg.message_id],
            )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_doc_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except Exception as exc:
        await usage_repo.log(db_user.id, "convert", "rotate_pdf", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
