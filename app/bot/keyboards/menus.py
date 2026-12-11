"""Inline keyboard builders for all DocuAI Telegram workflows."""

from __future__ import annotations

from typing import Sequence
import uuid

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.core.i18n import LANGUAGE_LABELS, t
from app.database.models.document import Document


def main_menu_kb(lang: str, is_admin: bool = False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("menu.ai_pdf", lang), callback_data="menu:ai_pdf")
    b.button(text=t("menu.converter", lang), callback_data="menu:converter")
    b.button(text=t("menu.ocr", lang), callback_data="menu:ocr")
    b.button(text=t("menu.translator", lang), callback_data="menu:translator")
    b.button(text=t("menu.generator", lang), callback_data="menu:generator")
    b.button(text=t("menu.my_files", lang), callback_data="menu:my_files")
    b.button(text=t("menu.plans", lang), callback_data="menu:plans")
    b.button(text=t("menu.upcoming", lang), callback_data="menu:upcoming")
    b.button(text=t("menu.stats", lang), callback_data="menu:stats")
    b.button(text=t("menu.settings", lang), callback_data="menu:settings")
    b.button(text=t("menu.help", lang), callback_data="menu:help")
    if is_admin:
        b.button(text=t("menu.admin", lang), callback_data="menu:admin")
    b.adjust(2, 2, 2, 2, 2, 1, 1)
    return b.as_markup()


def cancel_kb(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t("menu.cancel", lang), callback_data="action:cancel")]
        ]
    )


def back_main_kb(lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t("menu.back_main", lang), callback_data="menu:main")]
        ]
    )


def file_download_only_kb(doc_id: uuid.UUID | str, lang: str) -> InlineKeyboardMarkup:
    """Single working Download button for intermediate files in multi-file outputs."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=t("my_files.btn_download", lang),
                    callback_data=f"file_dl:{doc_id}",
                )
            ]
        ]
    )


def file_result_kb(doc_id: uuid.UUID | str, lang: str) -> InlineKeyboardMarkup:
    """Working Download button + navigation attached to converted/generated/processed outputs."""
    b = InlineKeyboardBuilder()
    b.button(text=t("my_files.btn_download", lang), callback_data=f"file_dl:{doc_id}")
    b.button(text=t("menu.my_files", lang), callback_data="menu:my_files")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(1, 2)
    return b.as_markup()


def language_kb(onboarding: bool = False) -> InlineKeyboardMarkup:
    prefix = "onboard_lang" if onboarding else "lang"
    b = InlineKeyboardBuilder()
    for code, label in LANGUAGE_LABELS.items():
        b.button(text=label, callback_data=f"{prefix}:{code}")
    b.adjust(3)
    return b.as_markup()


def ai_pdf_menu_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("ai_pdf.btn_summarize", lang), callback_data="aipdf:summarize")
    b.button(text=t("ai_pdf.btn_qa", lang), callback_data="aipdf:qa")
    b.button(text=t("ai_pdf.btn_keypoints", lang), callback_data="aipdf:keypoints")
    b.button(text=t("ai_pdf.btn_entities", lang), callback_data="aipdf:entities")
    b.button(text=t("ai_pdf.btn_explain", lang), callback_data="aipdf:explain")
    b.button(text=t("ai_pdf.btn_multidoc", lang), callback_data="aipdf:multidoc")
    b.button(text=t("upcoming.contract_ai", lang), callback_data="soon:contract_ai")
    b.button(text=t("upcoming.voice_doc", lang), callback_data="soon:voice_doc")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 2, 2, 2, 1)
    return b.as_markup()


def summary_length_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("ai_pdf.len_short", lang), callback_data="aipdf_len:short")
    b.button(text=t("ai_pdf.len_medium", lang), callback_data="aipdf_len:medium")
    b.button(text=t("ai_pdf.len_detailed", lang), callback_data="aipdf_len:detailed")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(3, 1)
    return b.as_markup()


def multi_doc_action_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("ai_pdf.btn_analyze_now", lang), callback_data="aipdf:multi_go")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(2)
    return b.as_markup()


def converter_menu_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    ops = [
        ("pdf_to_docx", t("converter.pdf_to_docx", lang)),
        ("docx_to_pdf", t("converter.docx_to_pdf", lang)),
        ("pdf_to_jpg", t("converter.pdf_to_jpg", lang)),
        ("jpg_to_pdf", t("converter.jpg_to_pdf", lang)),
        ("png_to_pdf", t("converter.png_to_pdf", lang)),
        ("xlsx_to_pdf", t("converter.xlsx_to_pdf", lang)),
        ("merge_pdf", t("converter.merge_pdf", lang)),
        ("split_pdf", t("converter.split_pdf", lang)),
        ("compress_pdf", t("converter.compress_pdf", lang)),
        ("rotate_pdf", t("converter.rotate_pdf", lang)),
        ("extract_pages", t("converter.extract_pages", lang)),
    ]
    for op, label in ops:
        b.button(text=label, callback_data=f"conv:{op}")
    b.button(text=t("upcoming.pdf_security", lang), callback_data="soon:pdf_security")
    b.button(text=t("upcoming.esign_pdf", lang), callback_data="soon:esign_pdf")
    b.button(text=t("upcoming.pptx_convert", lang), callback_data="soon:pptx_convert")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 2, 2, 2, 2, 2, 2, 1)
    return b.as_markup()


def merge_action_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("converter.btn_merge_now", lang), callback_data="conv:merge_go")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(2)
    return b.as_markup()


def rotate_angle_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="↻ 90°", callback_data="conv_rot:90")
    b.button(text="↻ 180°", callback_data="conv_rot:180")
    b.button(text="↻ 270°", callback_data="conv_rot:270")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(3, 1)
    return b.as_markup()


def ocr_menu_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("ocr.img_to_text", lang), callback_data="ocr:img_to_text")
    b.button(text=t("ocr.pdf_to_text", lang), callback_data="ocr:pdf_to_text")
    b.button(text=t("ocr.img_to_docx", lang), callback_data="ocr:img_to_docx")
    b.button(text=t("ocr.table_extract", lang), callback_data="ocr:table_extract")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 2, 1)
    return b.as_markup()


def ocr_lang_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("ocr.lang_all", lang), callback_data="ocr_lang:all")
    b.button(text=t("ocr.lang_uz", lang), callback_data="ocr_lang:uz")
    b.button(text=t("ocr.lang_en", lang), callback_data="ocr_lang:en")
    b.button(text=t("ocr.lang_ru", lang), callback_data="ocr_lang:ru")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(2, 2, 1)
    return b.as_markup()


def translator_menu_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("translator.mode_text", lang), callback_data="trans_mode:text")
    b.button(text=t("translator.mode_doc", lang), callback_data="trans_mode:doc")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(1, 1, 1)
    return b.as_markup()


def target_language_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    targets = [
        ("uz", "🇺🇿 O'zbekcha"),
        ("en", "🇬🇧 English"),
        ("ru", "🇷🇺 Русский"),
        ("de", "🇩🇪 Deutsch"),
        ("fr", "🇫🇷 Français"),
        ("tr", "🇹🇷 Türkçe"),
        ("es", "🇪🇸 Español"),
        ("ar", "🇸🇦 العربية"),
    ]
    for code, label in targets:
        b.button(text=label, callback_data=f"trans_lang:{code}")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(3, 3, 2, 1)
    return b.as_markup()


def translator_pages_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("translator.btn_all_pages", lang), callback_data="trans_pages:all")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(2)
    return b.as_markup()


def generator_menu_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    types = [
        "cv",
        "cover_letter",
        "business_letter",
        "application",
        "invoice",
        "report",
        "meeting_summary",
        "proposal",
    ]
    for dt in types:
        b.button(text=t(f"generator.{dt}", lang), callback_data=f"gen:{dt}")
    b.button(text=t("upcoming.pptx_gen", lang), callback_data="soon:pptx_gen")
    b.button(text=t("upcoming.contract_gen", lang), callback_data="soon:contract_gen")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 2, 2, 2, 2, 1)
    return b.as_markup()


def generator_format_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("generator.fmt_both", lang), callback_data="gen_fmt:both")
    b.button(text=t("generator.fmt_docx", lang), callback_data="gen_fmt:docx")
    b.button(text=t("generator.fmt_pdf", lang), callback_data="gen_fmt:pdf")
    b.button(text=t("menu.cancel", lang), callback_data="action:cancel")
    b.adjust(1, 2, 1)
    return b.as_markup()


def my_files_kb(docs: Sequence[Document], lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for doc in docs:
        size_kb = max(1, doc.file_size_bytes // 1024)
        short_name = doc.original_filename[:28]
        b.button(
            text=f"📄 {short_name} ({size_kb} KB)",
            callback_data=f"file_dl:{doc.id}",
        )
        b.button(
            text="🗑️",
            callback_data=f"file_del:{doc.id}",
        )
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    rows = [2] * len(docs) + [1]
    b.adjust(*rows)
    return b.as_markup()


def settings_kb(lang: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text=t("settings.btn_language", lang), callback_data="settings:lang")
    b.button(text=t("settings.btn_plan_info", lang), callback_data="settings:plans")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 1)
    return b.as_markup()


def plans_info_kb(lang: str, is_pro: bool = False) -> InlineKeyboardMarkup:
    """Subscription plans view with FREE vs PRO ($1 discounted from $3) actions."""
    b = InlineKeyboardBuilder()
    if is_pro:
        b.button(text=t("plans.btn_already_pro", lang), callback_data="plan:already_pro")
    else:
        b.button(text=t("plans.btn_upgrade_pro", lang), callback_data="plan:upgrade_pro")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(1, 1)
    return b.as_markup()


def quota_upgrade_kb(lang: str) -> InlineKeyboardMarkup:
    """Quick upgrade prompt shown when a user hits FREE plan limits."""
    b = InlineKeyboardBuilder()
    b.button(text=t("plans.btn_upgrade_pro", lang), callback_data="plan:upgrade_pro")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(1, 1)
    return b.as_markup()


def upcoming_menu_kb(lang: str) -> InlineKeyboardMarkup:
    """Roadmap menu listing upcoming features & plans (all marked Will be added soon)."""
    b = InlineKeyboardBuilder()
    upcoming_keys = [
        "pptx_gen",
        "voice_doc",
        "contract_ai",
        "esign_pdf",
        "pdf_security",
        "batch_ops",
        "cloud_sync",
        "team_workspace",
    ]
    for key in upcoming_keys:
        b.button(text=t(f"upcoming.{key}", lang), callback_data=f"soon:{key}")
    b.button(text=t("menu.back_main", lang), callback_data="menu:main")
    b.adjust(2, 2, 2, 2, 1)
    return b.as_markup()
