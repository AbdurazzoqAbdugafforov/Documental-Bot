"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes import admin, dashboard, health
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
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(admin.router)
    app.include_router(dashboard.router)
    return app


app = create_app()
