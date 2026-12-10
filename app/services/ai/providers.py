"""Concrete AI provider implementations: Groq, OpenRouter, Gemini, Ollama, OpenAI-compatible."""

from __future__ import annotations

from typing import List, Optional

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.ai.base import AIResponse, BaseAIProvider

logger = get_logger(__name__)


class OpenAICompatibleProvider(BaseAIProvider):
    """Supports Groq, OpenRouter, and any OpenAI-compatible chat completions API."""

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        extra_headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.extra_headers = extra_headers or {}

    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        timeout = get_settings().ai_request_timeout_seconds
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"].strip()
        tokens = int(data.get("usage", {}).get("total_tokens", 0))
        return AIResponse(
            content=content,
            provider=self.name,
            model=self.model,
            tokens_used=tokens,
        )


class GeminiProvider(BaseAIProvider):
    """Google Gemini API provider using the REST generateContent endpoint."""

    name = "gemini"

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key = api_key
        self.model = model

    def is_configured(self) -> bool:
        return bool(self.api_key and self.model)

    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        timeout = get_settings().ai_request_timeout_seconds
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        body: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_prompt:
            body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                json=body,
            )
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError("Gemini returned no candidates.")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        usage = data.get("usageMetadata", {})
        tokens = int(usage.get("totalTokenCount", 0))
        return AIResponse(
            content=text,
            provider=self.name,
            model=self.model,
            tokens_used=tokens,
        )


class OllamaProvider(BaseAIProvider):
    """Local Ollama provider for 100% free, private, offline inference & embeddings."""

    name = "ollama"

    def __init__(self, base_url: str, model: str, embed_model: str = "nomic-embed-text") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.embed_model = embed_model

    def is_configured(self) -> bool:
        return bool(self.base_url and self.model)

    async def is_healthy(self) -> bool:
        if not self.is_configured():
            return False
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False

    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        timeout = get_settings().ai_request_timeout_seconds
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=2.0)) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data.get("message", {}).get("content", "").strip()
        tokens = int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))
        return AIResponse(
            content=content,
            provider=self.name,
            model=self.model,
            tokens_used=tokens,
        )

    async def embed(self, texts: List[str]) -> Optional[List[List[float]]]:
        if not self.is_configured() or not self.embed_model:
            return None
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{self.base_url}/api/embed",
                    json={"model": self.embed_model, "input": texts},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    embeddings = data.get("embeddings")
                    if isinstance(embeddings, list) and len(embeddings) == len(texts):
                        return embeddings
        except Exception as exc:
            logger.debug("ollama_embed_unavailable", error=str(exc))
        return None
