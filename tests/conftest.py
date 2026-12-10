"""Shared pytest fixtures for unit and integration tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session_factory, init_db
from app.services.ai.base import AIResponse, BaseAIProvider
from app.services.ai.manager import AIService


class FakeAIProvider(BaseAIProvider):
    """Deterministic in-memory AI provider for testing AI workflows without external network calls."""

    name = "fake_ai"

    def __init__(self, reply_text: str | None = None, should_fail: bool = False) -> None:
        self.reply_text = reply_text
        self.should_fail = should_fail
        self.calls: list[dict] = []

    def is_configured(self) -> bool:
        return True

    async def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        self.calls.append({"prompt": prompt, "system_prompt": system_prompt})
        if self.should_fail:
            raise RuntimeError("Simulated provider failure")
        if self.reply_text is not None:
            text = self.reply_text
        elif "<<<SEP>>>" in prompt:
            # Echo back translated segments preserving <<<SEP>>>
            body = prompt.split("\n\n", 1)[-1]
            parts = [f"[TR] {p.strip()}" for p in body.split("<<<SEP>>>")]
            text = "\n<<<SEP>>>\n".join(parts)
        else:
            text = (
                "# Sample Generated Document\n\n"
                "## Executive Summary\n"
                "This document was generated for automated testing.\n\n"
                "## Details\n"
                "- Item one with **important** highlight\n"
                "- Item two\n\n"
                "| Item | Qty | Total |\n"
                "| --- | --- | --- |\n"
                "| Consulting | 2 | $400 |\n"
            )
        return AIResponse(content=text, provider=self.name, model="fake-1", tokens_used=42)


@pytest.fixture
def fake_ai_service() -> AIService:
    return AIService(providers=[FakeAIProvider()])


@pytest_asyncio.fixture
async def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    """Provide a fresh isolated SQLite database per test."""
    db_file = tmp_path / "test_docuai.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("DATABASE_URL_SYNC", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("TEMP_DIR", str(tmp_path / "storage" / "tmp"))
    monkeypatch.setenv("ADMIN_API_KEY", "test-secret-admin-key")
    monkeypatch.setenv("ADMIN_TELEGRAM_IDS", "999000111")

    get_settings.cache_clear()
    await close_db()
    await init_db()

    factory = get_session_factory()
    async with factory() as session:
        await seed_defaults(session)
        await session.commit()

    async with factory() as session:
        yield session
        await session.rollback()

    await close_db()
    get_settings.cache_clear()
