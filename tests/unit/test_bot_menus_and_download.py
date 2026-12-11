"""Unit tests for upcoming feature menus ('Will be added soon') and working download buttons."""

from __future__ import annotations

import uuid
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.handlers.start import cb_coming_soon, cb_download_file, cb_upcoming_menu
from app.bot.keyboards.menus import (
    ai_pdf_menu_kb,
    converter_menu_kb,
    file_download_only_kb,
    file_result_kb,
    generator_menu_kb,
    main_menu_kb,
    plans_info_kb,
    upcoming_menu_kb,
)
from app.core.exceptions import ValidationError
from app.core.i18n import t
from app.core.security import validate_file
from app.database.repositories.document_repo import DocumentRepository
from app.database.repositories.user_repo import UserRepository
from app.database.seed import seed_defaults


def _flatten_callbacks(markup) -> list[tuple[str, str]]:
    return [
        (btn.text, btn.callback_data or "")
        for row in markup.inline_keyboard
        for btn in row
    ]


@pytest.mark.parametrize("lang", ["uz", "en", "ru"])
def test_file_result_keyboards_have_working_download_callback(lang: str):
    doc_id = uuid.uuid4()
    res_btns = _flatten_callbacks(file_result_kb(doc_id, lang))
    dl_only_btns = _flatten_callbacks(file_download_only_kb(doc_id, lang))

    assert any(cb == f"file_dl:{doc_id}" for _, cb in res_btns)
    assert any(cb == "menu:my_files" for _, cb in res_btns)
    assert any(cb == "menu:main" for _, cb in res_btns)
    assert not any(cb.startswith("soon:") for _, cb in res_btns)

    assert dl_only_btns == [(t("my_files.btn_download", lang), f"file_dl:{doc_id}")]


@pytest.mark.parametrize("lang", ["uz", "en", "ru"])
def test_upcoming_menus_and_plans_have_soon_callbacks(lang: str):
    main_cbs = [cb for _, cb in _flatten_callbacks(main_menu_kb(lang))]
    assert "menu:upcoming" in main_cbs
    assert "menu:plans" in main_cbs

    for builder in (upcoming_menu_kb, ai_pdf_menu_kb, converter_menu_kb, generator_menu_kb):
        soon_cbs = [cb for _, cb in _flatten_callbacks(builder(lang)) if cb.startswith("soon:")]
        assert len(soon_cbs) >= 2
        for cb in soon_cbs:
            key = cb.split(":", 1)[1]
            label = t(f"upcoming.{key}", lang)
            assert label != f"upcoming.{key}"
            alert = t("upcoming.soon_alert", lang, feature=label)
            assert "Will be added soon" in alert

    # Verify FREE & PRO ($1 discounted from $3) plan UI & keyboards
    free_plan_cbs = [cb for _, cb in _flatten_callbacks(plans_info_kb(lang, is_pro=False))]
    assert "plan:upgrade_pro" in free_plan_cbs
    pro_plan_cbs = [cb for _, cb in _flatten_callbacks(plans_info_kb(lang, is_pro=True))]
    assert "plan:already_pro" in pro_plan_cbs

    plans_text = t(
        "settings.plans_info",
        lang,
        current_plan="FREE",
        free_ai=10,
        free_doc=15,
        free_mb=10,
        free_pages=25,
        pro_ai=150,
        pro_doc=200,
        pro_mb=50,
        pro_pages=300,
    )
    assert "<s>$3</s>" in plans_text
    assert "$1" in plans_text


@pytest.mark.asyncio
async def test_cb_coming_soon_returns_will_be_added_soon_alert():
    callback = MagicMock()
    callback.data = "soon:pptx_gen"
    callback.answer = AsyncMock()

    await cb_coming_soon(callback, lang="uz")
    callback.answer.assert_awaited_once()
    args, kwargs = callback.answer.call_args
    assert "Will be added soon" in args[0]
    assert kwargs.get("show_alert") is True


@pytest.mark.asyncio
async def test_cb_upcoming_menu_renders_roadmap():
    callback = MagicMock()
    callback.message = MagicMock()
    callback.message.text = "main menu"
    edited_msg = MagicMock(message_id=42)
    callback.message.edit_text = AsyncMock(return_value=edited_msg)
    callback.answer = AsyncMock()

    state = MagicMock()
    state.clear = AsyncMock()
    state.update_data = AsyncMock()

    await cb_upcoming_menu(callback, state, lang="en")
    state.clear.assert_awaited_once()
    callback.message.edit_text.assert_awaited_once()
    callback.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_cb_download_file_sends_owned_document(db_session, tmp_path: Path):
    await seed_defaults(db_session)
    user, _ = await UserRepository(db_session).get_or_create(
        telegram_id=777001, username="dl_tester", first_name="DL"
    )
    sample_file = tmp_path / "converted.txt"
    sample_file.write_text("Converted content ready to download", encoding="utf-8")

    doc = await DocumentRepository(db_session).create_document(
        user_id=user.id,
        original_filename="converted.txt",
        stored_filename="stored_converted.txt",
        file_path=str(sample_file),
        mime_type="text/plain",
        file_extension=".txt",
        file_size_bytes=sample_file.stat().st_size,
        sha256_hash="abc123",
        source_type="converted",
    )

    callback = MagicMock()
    callback.data = f"file_dl:{doc.id}"
    callback.bot = MagicMock()
    callback.bot.send_chat_action = AsyncMock()
    callback.message = MagicMock()
    callback.message.chat = MagicMock(id=777001)
    callback.message.answer_document = AsyncMock()
    callback.answer = AsyncMock()

    await cb_download_file(callback, db_session, user, lang="uz")

    callback.answer.assert_awaited_once_with("⬇️")
    callback.message.answer_document.assert_awaited_once()
    sent_file = callback.message.answer_document.call_args.args[0]
    assert Path(sent_file.path) == sample_file
    assert sent_file.filename == "converted.txt"


def test_validate_file_accepts_real_zip_and_rejects_fake_zip(tmp_path: Path):
    real_zip = tmp_path / "bundle.zip"
    with zipfile.ZipFile(real_zip, "w") as zf:
        zf.writestr("page_1.txt", "hello")
    mime, size = validate_file(real_zip)
    assert "zip" in mime or mime == "application/octet-stream"
    assert size > 0

    fake_zip = tmp_path / "fake.zip"
    fake_zip.write_bytes(b"NOT_A_ZIP_FILE")
    with pytest.raises(ValidationError):
        validate_file(fake_zip)
