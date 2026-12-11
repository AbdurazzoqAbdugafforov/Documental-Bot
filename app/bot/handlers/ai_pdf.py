"""AI PDF Assistant Telegram handlers."""

from __future__ import annotations

import html
import time
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menus import (
    ai_pdf_menu_kb,
    back_main_kb,
    cancel_kb,
    file_result_kb,
    multi_doc_action_kb,
    quota_upgrade_kb,
    summary_length_kb,
)
from app.bot.states import AIPDFStates
from app.bot.utils import (
    cleanup_action_messages,
    download_telegram_file,
    register_text_output,
    safe_delete,
    send_long_text,
    smart_edit,
)
from app.core.exceptions import AIUnavailableError, QuotaExceededError, ValidationError
from app.core.i18n import t
from app.core.security import safe_user_error
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.usage_repo import UsageRepository
from app.services.ai.rag import DocumentRAG
from app.services.pdf.service import PDFService

router = Router(name="ai_pdf")

_VALID_SUMMARY_LENGTHS = {"short", "medium", "detailed"}


class _RAGSessionCache:
    """Bounded LRU + TTL cache so in-memory RAG indices never exhaust server RAM."""

    def __init__(self, max_entries: int = 50, ttl_seconds: int = 1800) -> None:
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._store: OrderedDict[int, tuple[float, DocumentRAG]] = OrderedDict()

    def _evict_expired(self, now: float) -> None:
        cutoff = now - self.ttl_seconds
        stale = [k for k, (ts, _) in self._store.items() if ts < cutoff]
        for k in stale:
            self._store.pop(k, None)

    def get(self, telegram_id: int) -> Optional[DocumentRAG]:
        now = time.monotonic()
        self._evict_expired(now)
        item = self._store.get(telegram_id)
        if item is None:
            return None
        self._store.move_to_end(telegram_id)
        self._store[telegram_id] = (now, item[1])
        return item[1]

    def set(self, telegram_id: int, rag: DocumentRAG) -> None:
        now = time.monotonic()
        self._evict_expired(now)
        self._store[telegram_id] = (now, rag)
        self._store.move_to_end(telegram_id)
        while len(self._store) > self.max_entries:
            self._store.popitem(last=False)


# Bounded per-user active RAG session cache (keyed by telegram_id)
_ACTIVE_RAG_SESSIONS = _RAGSessionCache(max_entries=50, ttl_seconds=1800)


@router.callback_query(F.data == "menu:ai_pdf")
async def cb_ai_pdf_menu(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await callback.message.edit_text(t("ai_pdf.title", lang), reply_markup=ai_pdf_menu_kb(lang))
    await callback.answer()


# ------------------------------------------------------------------
# Summarize PDF (Short / Medium / Detailed)
# ------------------------------------------------------------------
@router.callback_query(F.data == "aipdf:summarize")
async def cb_summarize_choose_len(callback: CallbackQuery, lang: str) -> None:
    await callback.message.edit_text(
        t("ai_pdf.choose_length", lang), reply_markup=summary_length_kb(lang)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("aipdf_len:"))
async def cb_summarize_prompt(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    length = callback.data.split(":", 1)[1]
    if length not in _VALID_SUMMARY_LENGTHS:
        await callback.answer("Invalid option", show_alert=True)
        return
    await state.set_state(AIPDFStates.waiting_pdf_summarize)
    msg = await smart_edit(callback, t("ai_pdf.send_pdf", lang), reply_markup=cancel_kb(lang))
    await state.update_data(summary_length=length, prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(AIPDFStates.waiting_pdf_summarize, F.document)
async def handle_pdf_summarize(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    length = data.get("summary_length", "medium")
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("common.downloading", lang))
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await status_msg.edit_text(t("ai_pdf.analyzing", lang))
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)

        resp = await PDFService().summarize(file_path, length=length, lang=lang)
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "ai_pdf", f"summarize_{length}",
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        stem = Path(doc_rec.original_filename).stem
        out_doc, _ = await register_text_output(
            session, db_user, resp.content, f"{stem}_summary_{length}.txt", "ai_result"
        )
        await send_long_text(
            message,
            f"📄 <b>Summary ({length})</b>\n\n{resp.content}",
            file_result_kb(out_doc.id, lang),
        )
        await cleanup_action_messages(
            bot, message.chat.id, state, extra_msg_ids=[status_msg.message_id, message.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "summarize", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "summarize", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()


# ------------------------------------------------------------------
# Ask Questions about PDF (RAG Chat)
# ------------------------------------------------------------------
@router.callback_query(F.data == "aipdf:qa")
async def cb_qa_start(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AIPDFStates.waiting_pdf_qa)
    await callback.message.edit_text(t("ai_pdf.send_pdf", lang), reply_markup=cancel_kb(lang))
    await callback.answer()


@router.message(AIPDFStates.waiting_pdf_qa, F.document)
async def handle_qa_upload(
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
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await status_msg.edit_text(t("common.processing", lang))
        rag, page_count = await PDFService().build_rag(file_path, source_name=doc_rec.original_filename)
        _ACTIVE_RAG_SESSIONS.set(db_user.telegram_id, rag)
        await state.set_state(AIPDFStates.qa_chatting)
        await status_msg.edit_text(
            t("ai_pdf.qa_ready", lang, name=html.escape(doc_rec.original_filename), pages=page_count, chunks=len(rag.chunks)),
            reply_markup=cancel_kb(lang),
        )
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()


@router.message(AIPDFStates.qa_chatting, F.text)
async def handle_qa_question(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    rag = _ACTIVE_RAG_SESSIONS.get(db_user.telegram_id)
    if rag is None:
        await state.clear()
        await message.answer(t("ai_pdf.send_pdf", lang), reply_markup=ai_pdf_menu_kb(lang))
        return

    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("ai_pdf.analyzing", lang))
    started = time.perf_counter()
    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        resp = await rag.answer_question(message.text or "", response_language=lang)
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "ai_pdf", "qa_question",
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        await status_msg.delete()
        await send_long_text(message, resp.content, reply_markup=cancel_kb(lang))
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "qa_question", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "qa_question", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=cancel_kb(lang))


# ------------------------------------------------------------------
# Key Points & Entities
# ------------------------------------------------------------------
@router.callback_query(F.data == "aipdf:keypoints")
async def cb_keypoints(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AIPDFStates.waiting_pdf_keypoints)
    msg = await smart_edit(callback, t("ai_pdf.send_pdf", lang), reply_markup=cancel_kb(lang))
    await state.update_data(prompt_msg_id=msg.message_id)
    await callback.answer()


@router.callback_query(F.data == "aipdf:entities")
async def cb_entities(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AIPDFStates.waiting_pdf_entities)
    msg = await smart_edit(callback, t("ai_pdf.send_pdf", lang), reply_markup=cancel_kb(lang))
    await state.update_data(prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(AIPDFStates.waiting_pdf_keypoints, F.document)
@router.message(AIPDFStates.waiting_pdf_entities, F.document)
async def handle_pdf_extraction_modes(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    current = await state.get_state()
    is_keypoints = current == AIPDFStates.waiting_pdf_keypoints.state
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("common.downloading", lang))
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        doc_rec, file_path = await download_telegram_file(
            bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
        )
        await status_msg.edit_text(t("ai_pdf.analyzing", lang))
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)

        svc = PDFService()
        resp = (
            await svc.extract_key_points(file_path, lang=lang)
            if is_keypoints
            else await svc.extract_entities(file_path, lang=lang)
        )
        ms = int((time.perf_counter() - started) * 1000)
        mode_slug = "keypoints" if is_keypoints else "entities"
        await usage_repo.log(
            db_user.id, "ai_pdf", mode_slug,
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        stem = Path(doc_rec.original_filename).stem
        out_doc, _ = await register_text_output(
            session, db_user, resp.content, f"{stem}_{mode_slug}.txt", "ai_result"
        )
        await send_long_text(message, resp.content, reply_markup=file_result_kb(out_doc.id, lang))
        await cleanup_action_messages(
            bot, message.chat.id, state, extra_msg_ids=[status_msg.message_id, message.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "extract", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "extract", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()


# ------------------------------------------------------------------
# Explain Difficult Text (Text or PDF)
# ------------------------------------------------------------------
@router.callback_query(F.data == "aipdf:explain")
async def cb_explain(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AIPDFStates.waiting_explain_input)
    await callback.message.edit_text(t("ai_pdf.explain_prompt", lang), reply_markup=cancel_kb(lang))
    await callback.answer()


@router.message(AIPDFStates.waiting_explain_input)
async def handle_explain_input(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    usage_repo = UsageRepository(session)
    status_msg = await message.answer(t("ai_pdf.analyzing", lang))
    started = time.perf_counter()
    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        svc = PDFService()
        if message.document:
            _, file_path = await download_telegram_file(
                bot, message, session, db_user, user_plan, allowed_extensions={".pdf"}
            )
            resp = await svc.explain_difficult_text(pdf_path=file_path, lang=lang)
        elif message.text:
            resp = await svc.explain_difficult_text(text=message.text, lang=lang)
        else:
            raise ValidationError("Please send text or a PDF file.")

        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "ai_pdf", "explain",
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        out_doc, _ = await register_text_output(
            session, db_user, resp.content, "DocuAI_explanation.txt", "ai_result"
        )
        await send_long_text(message, resp.content, reply_markup=file_result_kb(out_doc.id, lang))
        await cleanup_action_messages(
            bot, message.chat.id, state, extra_msg_ids=[status_msg.message_id, message.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "explain", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except ValidationError as exc:
        await status_msg.edit_text(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=cancel_kb(lang))
    except Exception as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "explain", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()


# ------------------------------------------------------------------
# Analyze Multiple PDFs
# ------------------------------------------------------------------
@router.callback_query(F.data == "aipdf:multidoc")
async def cb_multidoc_start(callback: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(AIPDFStates.waiting_multi_pdfs)
    msg = await smart_edit(
        callback,
        t("ai_pdf.send_multi_pdf", lang),
        reply_markup=multi_doc_action_kb(lang),
    )
    await state.update_data(multi_pdf_paths=[], prompt_msg_id=msg.message_id)
    await callback.answer()


@router.message(AIPDFStates.waiting_multi_pdfs, F.document)
async def handle_multidoc_upload(
    message: Message,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    paths = list(data.get("multi_pdf_paths", []))
    max_batch = 10 if user_plan.code == "PRO" else 2
    if len(paths) >= max_batch:
        await message.answer(
            t("common.error_batch_limit", lang, limit=max_batch, plan=user_plan.code),
            reply_markup=multi_doc_action_kb(lang),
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
            t("ai_pdf.multi_added", lang, name=html.escape(doc_rec.original_filename), count=len(paths)),
            reply_markup=multi_doc_action_kb(lang),
        )
        await state.update_data(
            multi_pdf_paths=paths,
            input_msg_ids=input_ids,
            prompt_msg_id=sent.message_id,
        )
    except ValidationError as exc:
        await message.answer(t("common.error_invalid_file", lang, reason=safe_user_error(exc)), reply_markup=multi_doc_action_kb(lang))


@router.callback_query(F.data == "aipdf:multi_go")
async def cb_multidoc_analyze(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    lang: str,
) -> None:
    data = await state.get_data()
    paths = [Path(p) for p in data.get("multi_pdf_paths", [])]
    if len(paths) < 2:
        await callback.answer(t("ai_pdf.multi_need_two", lang), show_alert=True)
        return

    usage_repo = UsageRepository(session)
    await callback.answer()
    status_msg = await callback.message.edit_text(t("ai_pdf.analyzing", lang))
    started = time.perf_counter()

    try:
        await usage_repo.check_quota(db_user.id, is_ai=True)
        await bot.send_chat_action(callback.message.chat.id, ChatAction.TYPING)
        resp = await PDFService().analyze_multiple_documents(paths, lang=lang)
        ms = int((time.perf_counter() - started) * 1000)
        await usage_repo.log(
            db_user.id, "ai_pdf", "multi_doc",
            ai_provider=resp.provider, tokens_used=resp.tokens_used, duration_ms=ms,
        )
        out_doc, _ = await register_text_output(
            session, db_user, resp.content, "DocuAI_multi_analysis.txt", "ai_result"
        )
        await send_long_text(
            callback.message, resp.content, reply_markup=file_result_kb(out_doc.id, lang)
        )
        await cleanup_action_messages(
            bot, callback.message.chat.id, state, extra_msg_ids=[status_msg.message_id]
        )
        await state.clear()
    except QuotaExceededError:
        await status_msg.edit_text(
            t("common.error_quota", lang, limit=user_plan.daily_ai_limit, plan=user_plan.code),
            reply_markup=quota_upgrade_kb(lang),
        )
        await state.clear()
    except AIUnavailableError as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "multi_doc", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_ai_unavailable", lang), reply_markup=back_main_kb(lang))
        await state.clear()
    except Exception as exc:
        await usage_repo.log(db_user.id, "ai_pdf", "multi_doc", success=False, error_message=str(exc))
        await status_msg.edit_text(t("common.error_generic", lang, error=safe_user_error(exc)), reply_markup=back_main_kb(lang))
        await state.clear()
