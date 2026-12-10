"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes import admin, dashboard, health
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session, init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    await init_db()
    async with get_session() as session:
        await seed_defaults(session)
    yield
    await close_db()


def create_app() -> FastAPI:
    app = FastAPI(
        title="DocuAI Backend & Admin API",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH"],
        allow_headers=["X-Admin-Key", "Content-Type"],
    )
    app.include_router(health.router)
    app.include_router(admin.router)
    app.include_router(dashboard.router)
    return app


app = create_app()
