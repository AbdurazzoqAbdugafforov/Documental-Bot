"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.routes import admin, dashboard, health
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.database.seed import seed_defaults
from app.database.session import close_db, get_session, init_db

logger = get_logger(__name__)

MAX_HTTP_BODY_BYTES = 1_048_576  # 1 MB ceiling to prevent JSON/body memory exhaustion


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
    async def security_and_limits_middleware(request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_HTTP_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={"detail": "Request payload too large."},
                    )
            except ValueError:
                return JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header."},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception("http_unhandled_exception", path=request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
        )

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
