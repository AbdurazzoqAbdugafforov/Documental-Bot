"""Secure Admin REST API endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies.auth import get_db, require_admin
from app.database.repositories.admin_repo import AdminRepository
from app.database.repositories.document_repo import DocumentRepository
from app.database.repositories.subscription_repo import SubscriptionRepository
from app.database.repositories.usage_repo import UsageRepository
from app.database.repositories.user_repo import UserRepository
from app.database.seed import PRO_DISCOUNT_PERCENT, PRO_ORIGINAL_PRICE_USD

router = APIRouter(
    prefix="/api/admin",
    tags=["Admin"],
    dependencies=[Depends(require_admin)],
)


class ChangePlanRequest(BaseModel):
    plan_code: str = Field(..., pattern="^(FREE|PRO)$")
    duration_days: Optional[int] = Field(default=None, ge=1, le=3650)
    notes: Optional[str] = Field(default=None, max_length=500)


class UpdatePlanLimitsRequest(BaseModel):
    daily_ai_limit: Optional[int] = Field(default=None, ge=0, le=100000)
    daily_doc_limit: Optional[int] = Field(default=None, ge=0, le=100000)
    max_file_size_mb: Optional[int] = Field(default=None, ge=1, le=500)
    max_pages_per_doc: Optional[int] = Field(default=None, ge=1, le=5000)


class CreateAnnouncementRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    message: str = Field(..., min_length=2, max_length=4000)
    target_language: Optional[str] = Field(default=None, pattern="^(uz|en|ru)$")
    target_plan: Optional[str] = Field(default=None, pattern="^(FREE|PRO)$")


class UpdateSettingRequest(BaseModel):
    value: str = Field(..., max_length=4000)
    value_type: str = Field(default="str", pattern="^(str|int|float|bool|json)$")
    description: Optional[str] = Field(default=None, max_length=500)


@router.get("/stats")
async def get_admin_stats(session: AsyncSession = Depends(get_db)) -> dict:
    user_repo = UserRepository(session)
    doc_repo = DocumentRepository(session)
    usage_repo = UsageRepository(session)
    sub_repo = SubscriptionRepository(session)

    return {
        "total_users": await user_repo.count_total(),
        "active_users_24h": await user_repo.count_active_since(24),
        "daily_registrations": await user_repo.count_registered_today(),
        "total_processed_files": await doc_repo.count_total_documents(),
        "total_ai_requests": await usage_repo.count_total_ai_requests(),
        "errors_last_24h": await usage_repo.count_recent_errors(24),
        "subscriptions": await sub_repo.subscription_breakdown(),
    }


@router.get("/users")
async def search_users(
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> list[dict]:
    user_repo = UserRepository(session)
    sub_repo = SubscriptionRepository(session)
    users = await user_repo.search(query=q, limit=limit, offset=offset)
    result = []
    for u in users:
        plan = await sub_repo.get_user_plan(u.id)
        result.append(
            {
                "id": str(u.id),
                "telegram_id": u.telegram_id,
                "username": u.username,
                "display_name": u.display_name,
                "language": u.language,
                "is_admin": u.is_admin,
                "is_blocked": u.is_blocked,
                "plan": plan.code,
                "created_at": u.created_at.isoformat() if u.created_at else None,
                "last_active_at": u.last_active_at.isoformat() if u.last_active_at else None,
            }
        )
    return result


@router.post("/users/{user_id}/block")
async def block_user(user_id: uuid.UUID, session: AsyncSession = Depends(get_db)) -> dict:
    user = await UserRepository(session).set_blocked(user_id, True)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return {"id": str(user.id), "is_blocked": user.is_blocked}


@router.post("/users/{user_id}/unblock")
async def unblock_user(user_id: uuid.UUID, session: AsyncSession = Depends(get_db)) -> dict:
    user = await UserRepository(session).set_blocked(user_id, False)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return {"id": str(user.id), "is_blocked": user.is_blocked}


@router.post("/users/{user_id}/plan")
async def change_user_plan(
    user_id: uuid.UUID,
    payload: ChangePlanRequest,
    session: AsyncSession = Depends(get_db),
) -> dict:
    user = await UserRepository(session).get_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    sub = await SubscriptionRepository(session).assign_plan(
        user_id=user.id,
        plan_code=payload.plan_code,
        duration_days=payload.duration_days,
        notes=payload.notes,
    )
    return {
        "user_id": str(user.id),
        "plan_code": payload.plan_code,
        "subscription_id": str(sub.id),
        "status": sub.status,
    }


@router.get("/plans")
async def list_plans(session: AsyncSession = Depends(get_db)) -> list[dict]:
    plans = await SubscriptionRepository(session).list_plans(active_only=True)
    return [
        {
            "id": str(p.id),
            "code": p.code,
            "name": p.name,
            "price_monthly_usd": float(p.price_monthly_usd),
            "original_price_monthly_usd": float(PRO_ORIGINAL_PRICE_USD) if p.code == "PRO" else float(p.price_monthly_usd),
            "discount_percent": PRO_DISCOUNT_PERCENT if p.code == "PRO" else 0,
            "daily_ai_limit": p.daily_ai_limit,
            "daily_doc_limit": p.daily_doc_limit,
            "max_file_size_mb": p.max_file_size_mb,
            "max_pages_per_doc": p.max_pages_per_doc,
            "priority_processing": p.priority_processing,
            "team_features_enabled": p.team_features_enabled,
        }
        for p in plans
    ]


@router.patch("/plans/{plan_code}")
async def update_plan_limits(
    plan_code: Annotated[str, Path(pattern="^(FREE|PRO)$")],
    payload: UpdatePlanLimitsRequest,
    session: AsyncSession = Depends(get_db),
) -> dict:
    plan = await SubscriptionRepository(session).update_plan_limits(
        plan_code=plan_code,
        daily_ai_limit=payload.daily_ai_limit,
        daily_doc_limit=payload.daily_doc_limit,
        max_file_size_mb=payload.max_file_size_mb,
        max_pages_per_doc=payload.max_pages_per_doc,
    )
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found")
    return {
        "code": plan.code,
        "daily_ai_limit": plan.daily_ai_limit,
        "daily_doc_limit": plan.daily_doc_limit,
        "max_file_size_mb": plan.max_file_size_mb,
        "max_pages_per_doc": plan.max_pages_per_doc,
    }


@router.get("/announcements")
async def list_announcements(session: AsyncSession = Depends(get_db)) -> list[dict]:
    items = await AdminRepository(session).list_announcements()
    return [
        {
            "id": str(a.id),
            "title": a.title,
            "message": a.message,
            "target_language": a.target_language,
            "target_plan": a.target_plan,
            "sent_count": a.sent_count,
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in items
    ]


@router.post("/announcements", status_code=status.HTTP_201_CREATED)
async def create_announcement(
    payload: CreateAnnouncementRequest,
    session: AsyncSession = Depends(get_db),
) -> dict:
    ann = await AdminRepository(session).create_announcement(
        title=payload.title,
        message=payload.message,
        target_language=payload.target_language,
        target_plan=payload.target_plan,
    )
    return {"id": str(ann.id), "title": ann.title, "created_at": ann.created_at.isoformat()}


@router.get("/settings")
async def list_settings(session: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = await AdminRepository(session).list_settings()
    return [
        {
            "key": r.key,
            "value": r.value,
            "value_type": r.value_type,
            "description": r.description,
        }
        for r in rows
    ]


@router.put("/settings/{key}")
async def update_setting(
    key: Annotated[str, Path(pattern=r"^[A-Za-z0-9_.-]{1,100}$")],
    payload: UpdateSettingRequest,
    session: AsyncSession = Depends(get_db),
) -> dict:
    row = await AdminRepository(session).set_setting(
        key=key,
        value=payload.value,
        value_type=payload.value_type,
        description=payload.description,
    )
    return {"key": row.key, "value": row.value}


@router.get("/errors")
async def recent_errors(
    limit: int = Query(default=30, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> list[dict]:
    rows = await UsageRepository(session).recent_errors(limit=limit)
    return [
        {
            "id": str(r.id),
            "user_id": str(r.user_id),
            "action_type": r.action_type,
            "service_name": r.service_name,
            "ai_provider": r.ai_provider,
            "error_message": r.error_message,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
