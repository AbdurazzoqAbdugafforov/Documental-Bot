"""System health and dependency readiness endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.api.dependencies.auth import get_db
from app.services.ai.manager import get_ai_service
from app.services.ocr.service import OCRService
from app.utils.files import find_libreoffice

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check(session: AsyncSession = Depends(get_db)) -> dict:
    """Return overall system health: DB, AI providers, OCR, and LibreOffice."""
    db_ok = True
    try:
        await session.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    ai_status = await get_ai_service().health_status()
    ocr = OCRService()
    ocr_available = ocr.is_available()

    return {
        "status": "ok" if db_ok else "degraded",
        "version": __version__,
        "database": "connected" if db_ok else "error",
        "ai_providers": ai_status,
        "ocr_tesseract": {
            "available": ocr_available,
            "languages": ocr.get_installed_languages() if ocr_available else [],
        },
        "libreoffice_available": find_libreoffice() is not None,
    }
