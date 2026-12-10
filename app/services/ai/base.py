"""Abstract base classes for AI providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional


@dataclass(slots=True)
class AIResponse:
    """Normalized response returned by any AI provider."""

    content: str
    provider: str
    model: str
    tokens_used: int = 0


class BaseAIProvider(ABC):
    """Interface implemented by every AI backend provider."""

    name: str = "base"

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if the provider has the required credentials/config."""

    @abstractmethod
    async def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> AIResponse:
        """Generate a text completion."""

    async def embed(self, texts: List[str]) -> Optional[List[List[float]]]:
        """Optional: return embedding vectors for texts, or None if unsupported."""
        return None

    async def is_healthy(self) -> bool:
        """Check whether the provider is currently reachable."""
        return self.is_configured()
