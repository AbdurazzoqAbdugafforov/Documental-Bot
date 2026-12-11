"""Integration tests for database models, ownership security, quotas, and FastAPI Admin API."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.main import create_app
from app.core.exceptions import QuotaExceededError, SecurityError
from app.database.repositories.document_repo import DocumentRepository
from app.database.repositories.subscription_repo import SubscriptionRepository
from app.database.repositories.usage_repo import UsageRepository
from app.database.repositories.user_repo import UserRepository


@pytest.mark.asyncio
async def test_user_plan_quota_and_file_ownership(db_session: AsyncSession, tmp_path: Path):
    user_repo = UserRepository(db_session)
    sub_repo = SubscriptionRepository(db_session)
    doc_repo = DocumentRepository(db_session)
    usage_repo = UsageRepository(db_session)

    user_a, created_a = await user_repo.get_or_create(
        telegram_id=10001, username="alice", first_name="Alice", language_code="en"
    )
    user_b, _ = await user_repo.get_or_create(
        telegram_id=10002, username="bob", first_name="Bob", language_code="uz"
    )
    assert created_a is True

    # Default plan is FREE
    plan = await sub_repo.get_user_plan(user_a.id)
    assert plan.code == "FREE"

    # Tighten FREE AI limit to 1 and verify quota enforcement
    await sub_repo.update_plan_limits("FREE", daily_ai_limit=1)
    await usage_repo.check_quota(user_a.id, is_ai=True)
    await usage_repo.log(user_a.id, "ai_pdf", "summarize")
    with pytest.raises(QuotaExceededError):
        await usage_repo.check_quota(user_a.id, is_ai=True)

    # Upgrade to PRO -> quota restored
    await sub_repo.assign_plan(user_a.id, "PRO", duration_days=30)
    used, limit, code = await usage_repo.check_quota(user_a.id, is_ai=True)
    assert code == "PRO" and limit > 1 and used == 1

    # Strict document ownership check
    f = tmp_path / "secret.pdf"
    f.write_bytes(b"%PDF-1.4\n%test\n")
    doc = await doc_repo.create_document(
        user_id=user_a.id,
        original_filename="secret.pdf",
        stored_filename="secret.pdf",
        file_path=str(f),
        mime_type="application/pdf",
        file_extension=".pdf",
        file_size_bytes=f.stat().st_size,
    )
    owned = await doc_repo.get_owned_document(doc.id, user_a.id)
    assert owned is not None and owned.id == doc.id

    with pytest.raises(SecurityError):
        await doc_repo.get_owned_document(doc.id, user_b.id)


@pytest.mark.asyncio
async def test_admin_api_auth_and_endpoints(db_session: AsyncSession):
    # Register a sample user
    user_repo = UserRepository(db_session)
    user, _ = await user_repo.get_or_create(
        telegram_id=555777, username="javohir", first_name="Javohir", language_code="uz"
    )
    await db_session.commit()

    app = create_app()
    headers = {"X-Admin-Key": "test-secret-admin-key"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/ping")).json() == {"status": "ok"}

        # Public health endpoint works
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["database"] == "connected"

        # Admin endpoint rejects missing/wrong key
        unauth = await client.get("/api/admin/stats")
        assert unauth.status_code == 401

        # Key in query string is no longer accepted (leaks into logs/history)
        via_query = await client.get("/api/admin/stats?api_key=test-secret-admin-key")
        assert via_query.status_code == 401

        # Detailed health is admin-only; public health exposes no provider info
        assert "ai_providers" not in health.json()
        assert (await client.get("/api/admin/health")).status_code == 401
        assert (await client.get("/api/admin/health", headers=headers)).status_code == 200

        # Dashboard is served with a strict CSP
        dash = await client.get("/admin")
        assert "frame-ancestors 'none'" in dash.headers["content-security-policy"]

        # Stats
        stats = await client.get("/api/admin/stats", headers=headers)
        assert stats.status_code == 200
        assert stats.json()["total_users"] >= 1

        # User search
        users = await client.get("/api/admin/users?q=javohir", headers=headers)
        assert users.status_code == 200
        assert len(users.json()) == 1

        # Block & Unblock
        blk = await client.post(f"/api/admin/users/{user.id}/block", headers=headers)
        assert blk.status_code == 200 and blk.json()["is_blocked"] is True
        unblk = await client.post(f"/api/admin/users/{user.id}/unblock", headers=headers)
        assert unblk.status_code == 200 and unblk.json()["is_blocked"] is False

        # Change plan to PRO
        ch = await client.post(
            f"/api/admin/users/{user.id}/plan",
            json={"plan_code": "PRO"},
            headers=headers,
        )
        assert ch.status_code == 200 and ch.json()["plan_code"] == "PRO"

        # Plans list returns FREE ($0) and PRO ($1 discounted from $3)
        plans_resp = await client.get("/api/admin/plans", headers=headers)
        assert plans_resp.status_code == 200
        plans_by_code = {p["code"]: p for p in plans_resp.json()}
        assert set(plans_by_code.keys()) == {"FREE", "PRO"}
        assert plans_by_code["FREE"]["price_monthly_usd"] == 0.0
        assert plans_by_code["PRO"]["price_monthly_usd"] == 1.0
        assert plans_by_code["PRO"]["original_price_monthly_usd"] == 3.0
        assert plans_by_code["PRO"]["discount_percent"] == 67

        # Oversized HTTP payload is rejected with 413
        big_resp = await client.post(
            "/api/admin/announcements",
            content=b"x",
            headers={**headers, "Content-Length": str(2 * 1024 * 1024)},
        )
        assert big_resp.status_code == 413

        # Update plan limits
        upd = await client.patch(
            "/api/admin/plans/PRO",
            json={"daily_ai_limit": 250, "max_file_size_mb": 75},
            headers=headers,
        )
        assert upd.status_code == 200
        assert upd.json()["daily_ai_limit"] == 250

        # Create announcement
        ann = await client.post(
            "/api/admin/announcements",
            json={"title": "Maintenance", "message": "Scheduled update tonight.", "target_language": "uz"},
            headers=headers,
        )
        assert ann.status_code == 201

        # Admin dashboard HTML renders
        dash = await client.get("/admin")
        assert dash.status_code == 200
        assert "DocuAI Admin Panel" in dash.text
