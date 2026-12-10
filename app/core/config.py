"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "DocuAI"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    secret_key: str = "change-me-in-production-secret-key-32-chars"

    # Telegram Bot
    telegram_bot_token: str = ""
    admin_telegram_ids: str = ""

    # FastAPI / Admin Panel
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    admin_api_key: str = "change-me-admin-api-key"

    # Database
    database_url: str = "sqlite+aiosqlite:///./storage/docuai.db"
    database_url_sync: str = "sqlite:///./storage/docuai.db"

    # Redis & Celery
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"
    use_celery: bool = False

    # Storage & Security
    storage_dir: str = "./storage"
    temp_dir: str = "./storage/tmp"
    temp_file_ttl_minutes: int = 60
    default_max_file_size_mb: int = 20
    rate_limit_requests_per_minute: int = 30
    cors_origins: str = ""

    # External Tools
    tesseract_cmd: str = ""
    tessdata_prefix: str = ""
    libreoffice_cmd: str = ""

    # AI Providers
    ai_provider_priority: str = "groq,openrouter,gemini,ollama"
    ai_request_timeout_seconds: int = 90

    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    openrouter_api_key: str = ""
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    ollama_embed_model: str = "nomic-embed-text"

    openai_compat_base_url: str = ""
    openai_compat_api_key: str = ""
    openai_compat_model: str = ""

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def reject_insecure_defaults(self) -> "Settings":
        """Refuse to start in production with placeholder or weak secrets."""
        if self.app_env.lower() == "production":
            for name in ("secret_key", "admin_api_key"):
                value = getattr(self, name) or ""
                if "change-me" in value or len(value) < 32:
                    raise ValueError(
                        f"{name.upper()} must be set to a strong random value (32+ chars) in production."
                    )
        return self

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_ids_list(self) -> List[int]:
        if not self.admin_telegram_ids:
            return []
        result: List[int] = []
        for raw in self.admin_telegram_ids.split(","):
            raw = raw.strip()
            if raw.isdigit():
                result.append(int(raw))
        return result

    @property
    def ai_providers_order(self) -> List[str]:
        return [p.strip().lower() for p in self.ai_provider_priority.split(",") if p.strip()]

    @property
    def storage_path(self) -> Path:
        p = Path(self.storage_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def uploads_path(self) -> Path:
        p = self.storage_path / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def outputs_path(self) -> Path:
        p = self.storage_path / "outputs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def temp_path(self) -> Path:
        p = Path(self.temp_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
