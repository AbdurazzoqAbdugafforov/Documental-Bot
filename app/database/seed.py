"""Seed default subscription plans and system settings."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.admin import SystemSetting
from app.database.models.subscription import Plan

DEFAULT_PLANS = [
    {
        "code": "FREE",
        "name": "Free",
        "description": "Essential AI document assistant & file conversion for personal use.",
        "price_monthly_usd": Decimal("0.00"),
        "daily_ai_limit": 15,
        "daily_doc_limit": 25,
        "max_file_size_mb": 15,
        "max_pages_per_doc": 50,
        "priority_processing": False,
        "team_features_enabled": False,
    },
    {
        "code": "PRO",
        "name": "Pro",
        "description": "Higher daily limits, larger files, advanced AI analysis, and priority processing.",
        "price_monthly_usd": Decimal("9.99"),
        "daily_ai_limit": 150,
        "daily_doc_limit": 200,
        "max_file_size_mb": 50,
        "max_pages_per_doc": 300,
        "priority_processing": True,
        "team_features_enabled": False,
    },
    {
        "code": "BUSINESS",
        "name": "Business",
        "description": "Enterprise limits, team functionality, and shared document workflows.",
        "price_monthly_usd": Decimal("29.99"),
        "daily_ai_limit": 1000,
        "daily_doc_limit": 1000,
        "max_file_size_mb": 100,
        "max_pages_per_doc": 1000,
        "priority_processing": True,
        "team_features_enabled": True,
    },
]

DEFAULT_SETTINGS = [
    ("maintenance_mode", "false", "bool", "Put the bot into maintenance mode"),
    ("temp_file_ttl_minutes", "60", "int", "Minutes before temporary files are cleaned up"),
    ("default_language", "en", "str", "Default language for new users (uz, en, ru)"),
]


async def seed_defaults(session: AsyncSession) -> None:
    """Idempotently seed default plans and system settings."""
    for pdata in DEFAULT_PLANS:
        existing = await session.execute(select(Plan).where(Plan.code == pdata["code"]))
        if existing.scalar_one_or_none() is None:
            session.add(Plan(**pdata))

    for key, val, vtype, desc in DEFAULT_SETTINGS:
        existing = await session.execute(select(SystemSetting).where(SystemSetting.key == key))
        if existing.scalar_one_or_none() is None:
            session.add(SystemSetting(key=key, value=val, value_type=vtype, description=desc))

    await session.flush()
