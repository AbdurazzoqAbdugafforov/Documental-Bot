"""Telegram file download, validation, output registration, and message helpers."""

from __future__ import annotations

import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ValidationError
from app.core.security import (
    compute_sha256,
    create_user_storage_dir,
    sanitize_filename,
    validate_file,
)
from app.database.models.document import Document
from app.database.models.subscription import Plan
from app.database.models.user import User
from app.database.repositories.document_repo import DocumentRepository


async def download_telegram_file(
    bot: Bot,
    message: Message,
    session: AsyncSession,
    db_user: User,
    user_plan: Plan,
    allowed_extensions: Optional[Iterable[str]] = None,
) -> tuple[Document, Path]:
    """
    Download an uploaded document or photo from Telegram, validate size/MIME/extension,
    store it in the user's isolated directory, and persist a Document record.
    """
    file_id: str
    raw_filename: str
    reported_size: int = 0

    if message.document:
        file_id = message.document.file_id
        raw_filename = message.document.file_name or f"document_{uuid.uuid4().hex[:8]}"
        reported_size = message.document.file_size or 0
    elif message.photo:
        largest = message.photo[-1]
        file_id = largest.file_id
        raw_filename = f"photo_{uuid.uuid4().hex[:8]}.jpg"
        reported_size = largest.file_size or 0
    else:
        raise ValidationError("Please send a file or photo.")

    max_bytes = user_plan.max_file_size_mb * 1024 * 1024
    if reported_size > max_bytes:
        raise ValidationError(
            f"File exceeds your plan limit of {user_plan.max_file_size_mb} MB."
        )

    safe_name = sanitize_filename(raw_filename)
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    user_dir = create_user_storage_dir(str(db_user.id))
    dest_path = user_dir / stored_name

    tg_file = await bot.get_file(file_id)
    if not tg_file.file_path:
        raise ValidationError("Could not retrieve file from Telegram servers.")
    await bot.download_file(tg_file.file_path, destination=dest_path)

    try:
        mime, size_bytes = validate_file(
            dest_path,
            allowed_extensions=allowed_extensions,
            max_size_mb=user_plan.max_file_size_mb,
        )
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise

    sha256 = compute_sha256(dest_path)
    page_count: Optional[int] = None
    if dest_path.suffix.lower() == ".pdf":
        try:
            import fitz

            with fitz.open(str(dest_path)) as pdf:
                page_count = len(pdf)
        except Exception as exc:
            dest_path.unlink(missing_ok=True)
            raise ValidationError("Could not read PDF file (corrupted or password-protected).") from exc

        if page_count is not None and page_count > user_plan.max_pages_per_doc:
            dest_path.unlink(missing_ok=True)
            raise ValidationError(
                f"PDF has {page_count} pages, exceeding your {user_plan.code} plan limit of "
                f"{user_plan.max_pages_per_doc} pages. Upgrade to PRO ($1/mo, was $3) for up to 300 pages."
            )

    doc_repo = DocumentRepository(session)
    doc_record = await doc_repo.create_document(
        user_id=db_user.id,
        original_filename=safe_name,
        stored_filename=stored_name,
        file_path=str(dest_path),
        mime_type=mime,
        file_extension=dest_path.suffix.lower(),
        file_size_bytes=size_bytes,
        sha256_hash=sha256,
        page_count=page_count,
        source_type="upload",
    )
    return doc_record, dest_path


async def register_output_file(
    session: AsyncSession,
    db_user: User,
    temp_file_path: Path,
    friendly_filename: str,
    source_type: str = "converted",
) -> tuple[Document, Path]:
    """Copy a generated/converted file into the user's persistent storage and record it in DB."""
    safe_name = sanitize_filename(friendly_filename)
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    user_dir = create_user_storage_dir(str(db_user.id))
    dest_path = user_dir / stored_name
    shutil.copy2(temp_file_path, dest_path)

    mime, size_bytes = validate_file(dest_path)
    sha256 = compute_sha256(dest_path)
    doc_repo = DocumentRepository(session)
    doc = await doc_repo.create_document(
        user_id=db_user.id,
        original_filename=safe_name,
        stored_filename=stored_name,
        file_path=str(dest_path),
        mime_type=mime,
        file_extension=dest_path.suffix.lower(),
        file_size_bytes=size_bytes,
        sha256_hash=sha256,
        source_type=source_type,
    )
    return doc, dest_path


async def register_text_output(
    session: AsyncSession,
    db_user: User,
    content: str,
    friendly_filename: str,
    source_type: str = "generated",
) -> tuple[Document, Path]:
    """Persist plain text output as a downloadable .txt file in the user's storage."""
    text_body = content.strip() or " "
    safe_name = sanitize_filename(friendly_filename)
    if not safe_name.lower().endswith(".txt"):
        safe_name = f"{safe_name}.txt"
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    user_dir = create_user_storage_dir(str(db_user.id))
    dest_path = user_dir / stored_name
    dest_path.write_text(text_body, encoding="utf-8")

    mime, size_bytes = validate_file(dest_path)
    sha256 = compute_sha256(dest_path)
    doc_repo = DocumentRepository(session)
    doc = await doc_repo.create_document(
        user_id=db_user.id,
        original_filename=safe_name,
        stored_filename=stored_name,
        file_path=str(dest_path),
        mime_type=mime,
        file_extension=dest_path.suffix.lower(),
        file_size_bytes=size_bytes,
        sha256_hash=sha256,
        source_type=source_type,
    )
    return doc, dest_path


def zip_files(files: Sequence[Path], zip_path: Path) -> Path:
    """Bundle multiple output files into a single ZIP archive."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    return zip_path


async def send_long_text(message: Message, text: str, reply_markup=None) -> None:
    """Safely send text longer than Telegram's 4096-character limit."""
    limit = 3900
    if len(text) <= limit:
        await message.answer(text, reply_markup=reply_markup)
        return

    chunks: List[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        cut = remaining.rfind("\n", 0, limit)
        if cut == -1:
            cut = limit
        chunks.append(remaining[:cut])
        remaining = remaining[cut:].lstrip("\n")

    for idx, part in enumerate(chunks):
        rm = reply_markup if idx == len(chunks) - 1 else None
        await message.answer(part, reply_markup=rm)


async def safe_delete(bot: Bot, chat_id: int, message_id: Optional[int]) -> None:
    """Silently delete a message if it still exists."""
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


async def smart_edit(
    callback: CallbackQuery,
    text: str,
    reply_markup=None,
) -> Message:
    """
    Edit the callback message in-place when it is a text message (0 extra messages).
    If it is a media/document message, remove its old buttons and send one clean message.
    """
    msg = callback.message
    if msg is not None and msg.text is not None:
        try:
            edited = await msg.edit_text(text, reply_markup=reply_markup)
            return edited if isinstance(edited, Message) else msg
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return msg
    if msg is not None:
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return await msg.answer(text, reply_markup=reply_markup)
    return await callback.bot.send_message(callback.from_user.id, text, reply_markup=reply_markup)


async def send_single_menu(
    message: Message,
    state: FSMContext,
    text: str,
    reply_markup=None,
) -> Message:
    """Delete the previously tracked menu/prompt message before sending a fresh one."""
    data = await state.get_data()
    prev_id = data.get("last_bot_msg_id")
    if prev_id and message.bot:
        await safe_delete(message.bot, message.chat.id, prev_id)
    sent = await message.answer(text, reply_markup=reply_markup)
    await state.update_data(last_bot_msg_id=sent.message_id)
    return sent


async def clear_tracked_prompt(bot: Bot, chat_id: int, state: FSMContext) -> None:
    """Remove the tracked prompt message once the user has replied with input."""
    data = await state.get_data()
    prompt_id = data.get("prompt_msg_id")
    if prompt_id:
        await safe_delete(bot, chat_id, prompt_id)
        await state.update_data(prompt_msg_id=None)


async def cleanup_action_messages(
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    extra_msg_ids: Sequence[Optional[int]] = (),
) -> None:
    """Delete all intermediate prompt, status, and user input messages after an action finishes."""
    data = await state.get_data()
    ids: list[int] = []
    for key in ("prompt_msg_id", "last_bot_msg_id"):
        val = data.get(key)
        if isinstance(val, int):
            ids.append(val)
    for mid in data.get("input_msg_ids", []):
        if isinstance(mid, int):
            ids.append(mid)
    for mid in extra_msg_ids:
        if isinstance(mid, int):
            ids.append(mid)

    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        return
    try:
        await bot.delete_messages(chat_id=chat_id, message_ids=unique_ids[:100])
    except Exception:
        for mid in unique_ids:
            await safe_delete(bot, chat_id, mid)


async def clear_chat_messages(
    bot: Bot,
    chat_id: int,
    up_to_message_id: int,
    max_lookback: int = 100,
) -> int:
    """
    Clear recent messages in a private chat (up to `max_lookback` messages back).
    Telegram Bot API allows deleting messages younger than 48 hours.
    """
    start_id = max(1, up_to_message_id - max_lookback + 1)
    all_ids = list(range(up_to_message_id, start_id - 1, -1))
    deleted = 0

    # Try fast batch delete first (Telegram Bot API supports up to 100 IDs per call)
    for i in range(0, len(all_ids), 100):
        batch = all_ids[i : i + 100]
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=batch)
            deleted += len(batch)
        except Exception:
            # Fallback: delete individually in smaller chunks if batch hits an undeletable ID
            for mid in batch:
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=mid)
                    deleted += 1
                except Exception:
                    continue
    return deleted
