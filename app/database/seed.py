"""Seed default subscription plans and system settings."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.admin import SystemSetting
from app.database.models.subscription import Plan

PRO_ORIGINAL_PRICE_USD = Decimal("3.00")
PRO_DISCOUNT_PRICE_USD = Decimal("1.00")
PRO_DISCOUNT_PERCENT = 67

DEFAULT_PLANS = [
    {
        "code": "FREE",
        "name": "Free",
        "description": "Essential AI document assistant & file conversion for everyday personal use.",
        "price_monthly_usd": Decimal("0.00"),
        "daily_ai_limit": 10,
        "daily_doc_limit": 15,
        "max_file_size_mb": 10,
        "max_pages_per_doc": 25,
        "priority_processing": False,
        "team_features_enabled": False,
        "is_active": True,
    },
    {
        "code": "PRO",
        "name": "Pro",
        "description": (
            "15x higher AI limits, 5x larger files, up to 300 PDF pages, "
            "extended multi-document analysis, and priority processing. Launch discount: $1/mo (was $3/mo)."
        ),
        "price_monthly_usd": PRO_DISCOUNT_PRICE_USD,
        "daily_ai_limit": 150,
        "daily_doc_limit": 200,
        "max_file_size_mb": 50,
        "max_pages_per_doc": 300,
        "priority_processing": True,
        "team_features_enabled": False,
        "is_active": True,
    },
]

DEFAULT_SETTINGS = [
    ("maintenance_mode", "false", "bool", "Put the bot into maintenance mode"),
    ("temp_file_ttl_minutes", "60", "int", "Minutes before temporary files are cleaned up"),
    ("default_language", "en", "str", "Default language for new users (uz, en, ru)"),
]


async def seed_defaults(session: AsyncSession) -> None:
    """Idempotently seed default FREE and PRO plans and system settings."""
    for pdata in DEFAULT_PLANS:
        res = await session.execute(select(Plan).where(Plan.code == pdata["code"]))
        existing = res.scalar_one_or_none()
        if existing is None:
            session.add(Plan(**pdata))
        else:
            # Keep launch pricing synced if an existing DB still has legacy $9.99 PRO pricing
            if pdata["code"] == "PRO" and existing.price_monthly_usd == Decimal("9.99"):
                existing.price_monthly_usd = pdata["price_monthly_usd"]
                existing.description = pdata["description"]
            existing.is_active = True

    # Deactivate legacy BUSINESS plan if present from older deployments
    legacy_biz = (
        await session.execute(select(Plan).where(Plan.code == "BUSINESS"))
    ).scalar_one_or_none()
    if legacy_biz is not None and legacy_biz.is_active:
        legacy_biz.is_active = False

    for key, val, vtype, desc in DEFAULT_SETTINGS:
        existing = await session.execute(select(SystemSetting).where(SystemSetting.key == key))
        if existing.scalar_one_or_none() is None:
            session.add(SystemSetting(key=key, value=val, value_type=vtype, description=desc))

    await session.flush()
