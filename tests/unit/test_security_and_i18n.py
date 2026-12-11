"""Unit tests for security controls, localization, and page range parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.exceptions import SecurityError, ValidationError
from app.core.i18n import t
from app.core.logging import redact_secrets
from app.core.security import safe_user_error, sanitize_filename, validate_file
from app.utils.files import parse_page_spec, parse_split_ranges


def test_sanitize_filename_blocks_traversal_and_executables():
    assert sanitize_filename("../../etc/passwd.pdf") == "passwd.pdf"
    assert sanitize_filename("my report (2026)!.docx") == "my_report_2026.docx"
    with pytest.raises(SecurityError):
        sanitize_filename("malware.exe")
    with pytest.raises(SecurityError):
        sanitize_filename("payload.ps1")


def test_validate_file_magic_bytes_and_empty_rejection(tmp_path: Path):
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(ValidationError):
        validate_file(empty, allowed_extensions={".pdf"})

    fake_pdf = tmp_path / "fake.pdf"
    fake_pdf.write_bytes(b"NOT_A_REAL_PDF_FILE")
    with pytest.raises(ValidationError):
        validate_file(fake_pdf, allowed_extensions={".pdf"})


def test_secret_redaction_masks_tokens():
    sample = "Error calling api_key=sk-1234567890abcdefghijklmnop with bot 123456789:ABCdefGHIjklMNOpqrSTUvwxYZ012345678"
    redacted = redact_secrets(sample)
    assert "sk-1234567890" not in redacted
    assert "ABCdefGHIjklMNO" not in redacted
    assert "***REDACTED***" in redacted


def test_i18n_translations_for_uz_en_ru():
    assert "AI PDF" in t("menu.ai_pdf", "en")
    assert "AI PDF" in t("menu.ai_pdf", "uz")
    assert "AI PDF" in t("menu.ai_pdf", "ru")
    assert t("menu.converter", "uz") != t("menu.converter", "en")
    assert t("menu.converter", "ru") != t("menu.converter", "en")


def test_page_spec_and_split_parsing():
    assert parse_page_spec("1, 3-5, 2", total_pages=6) == [0, 2, 3, 4, 1]
    assert parse_page_spec("all", total_pages=3) == [0, 1, 2]
    assert parse_split_ranges("1-2, 3-4", total_pages=4) == [[0, 1], [2, 3]]
    with pytest.raises(ValidationError):
        parse_page_spec("1-10", total_pages=5)


def test_production_rejects_placeholder_secrets():
    import pytest
    from pydantic import ValidationError as PydanticValidationError

    from app.core.config import Settings

    with pytest.raises(PydanticValidationError):
        Settings(_env_file=None, app_env="production", admin_api_key="change-me-admin-api-key")
    ok = Settings(
        _env_file=None,
        app_env="production",
        secret_key="x" * 40,
        admin_api_key="y" * 40,
    )
    assert ok.app_env == "production"


def test_neon_style_database_url_is_normalized():
    from app.core.config import Settings

    s = Settings(
        _env_file=None,
        database_url="postgresql://u:p@ep-x.eu-central-1.aws.neon.tech/db?sslmode=require&channel_binding=require",
    )
    assert s.database_url == "postgresql+asyncpg://u:p@ep-x.eu-central-1.aws.neon.tech/db?ssl=require"
    assert s.database_url_sync == "postgresql+psycopg2://u:p@ep-x.eu-central-1.aws.neon.tech/db?sslmode=require"


def test_zip_slip_and_zip_bomb_are_blocked(tmp_path: Path):
    import zipfile

    # Zip-slip traversal entry
    slip_zip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../../evil.txt", "pwned")
    with pytest.raises(SecurityError):
        validate_file(slip_zip, allowed_extensions={".zip"})

    # High compression ratio bomb (>100:1, >1 MB uncompressed)
    bomb_zip = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("zeros.txt", b"0" * (2 * 1024 * 1024))
    with pytest.raises(SecurityError):
        validate_file(bomb_zip, allowed_extensions={".zip"})


def test_safe_user_error_escapes_html_and_hides_paths():
    exc = RuntimeError(
        "Failed at C:\\Users\\secret\\db.py with <script>alert(1)</script> and api_key=sk-1234567890abcdefghijklmnop"
    )
    cleaned = safe_user_error(exc)
    assert "C:\\Users\\secret" not in cleaned
    assert "<script>" not in cleaned
    assert "sk-1234567890" not in cleaned
    assert "&lt;script&gt;" in cleaned


def test_rag_session_cache_evicts_oldest_entries():
    from app.bot.handlers.ai_pdf import _RAGSessionCache

    cache = _RAGSessionCache(max_entries=2, ttl_seconds=60)
    cache.set(1, "rag1")  # type: ignore[arg-type]
    cache.set(2, "rag2")  # type: ignore[arg-type]
    cache.set(3, "rag3")  # type: ignore[arg-type]
    assert cache.get(1) is None
    assert cache.get(2) == "rag2"
    assert cache.get(3) == "rag3"


def test_split_ranges_blocks_excessive_parts():
    with pytest.raises(ValidationError):
        parse_split_ranges("all", total_pages=500, max_parts=100)
