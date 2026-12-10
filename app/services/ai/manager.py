"""AI service manager with multi-provider priority and automatic failover."""

from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from app.core.config import get_settings
from app.core.exceptions import AIUnavailableError
from app.core.logging import get_logger
from app.services.ai.base import AIResponse, BaseAIProvider
from app.services.ai.providers import (
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
)

logger = get_logger(__name__)


class AIService:
    """Orchestrates configured AI providers with transparent failover."""

    def __init__(self, providers: Optional[List[BaseAIProvider]] = None) -> None:
        self.providers: List[BaseAIProvider] = (
            providers if providers is not None else self._build_default_providers()
        )

    @staticmethod
    def _build_default_providers() -> List[BaseAIProvider]:
        settings = get_settings()
        registry: dict[str, BaseAIProvider] = {
            "groq": OpenAICompatibleProvider(
                name="groq",
                base_url="https://api.groq.com/openai/v1",
                api_key=settings.groq_api_key,
                model=settings.groq_model,
            ),
            "openrouter": OpenAICompatibleProvider(
                name="openrouter",
                base_url="https://openrouter.ai/api/v1",
                api_key=settings.openrouter_api_key,
                model=settings.openrouter_model,
                extra_headers={"HTTP-Referer": "https://docuai.local", "X-Title": "DocuAI"},
            ),
            "gemini": GeminiProvider(
                api_key=settings.gemini_api_key,
                model=settings.gemini_model,
            ),
            "openai_compatible": OpenAICompatibleProvider(
                name="openai_compatible",
                base_url=settings.openai_compat_base_url,
                api_key=settings.openai_compat_api_key,
                model=settings.openai_compat_model,
            ),
            "ollama": OllamaProvider(
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                embed_model=settings.ollama_embed_model,
            ),
        }
        ordered: List[BaseAIProvider] = []
        for name in settings.ai_providers_order:
            prov = registry.get(name)
            if prov is not None and prov.is_configured():
                ordered.append(prov)
        return ordered

    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        """Try each configured provider in priority order until one succeeds."""
        if not self.providers:
            raise AIUnavailableError("No AI providers are configured.")

        errors: list[str] = []
        for provider in self.providers:
            try:
                response = await provider.generate(
                    prompt=prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                if response.content:
                    return response
            except Exception as exc:
                logger.warning(
                    "ai_provider_failed",
                    provider=provider.name,
                    error=str(exc),
                )
                errors.append(f"{provider.name}: {exc}")

        raise AIUnavailableError(
            "All configured AI providers failed: " + "; ".join(errors)
        )

    async def embed(self, texts: List[str]) -> Optional[List[List[float]]]:
        """Attempt to compute embeddings using any provider that supports them."""
        for provider in self.providers:
            vectors = await provider.embed(texts)
            if vectors is not None:
                return vectors
        return None

    async def health_status(self) -> dict[str, bool]:
        """Return reachability status for each configured provider."""
        status: dict[str, bool] = {}
        for provider in self.providers:
            status[provider.name] = await provider.is_healthy()
        return status


@lru_cache(maxsize=1)
def get_ai_service() -> AIService:
    """Return cached AIService singleton."""
    return AIService()
