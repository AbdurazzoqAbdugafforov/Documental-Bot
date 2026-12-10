"""Provider-independent AI service with automatic failover and RAG retrieval."""

from app.services.ai.base import AIResponse, BaseAIProvider
from app.services.ai.manager import AIService, get_ai_service
from app.services.ai.rag import DocumentChunk, DocumentRAG

__all__ = [
    "AIResponse",
    "BaseAIProvider",
    "AIService",
    "get_ai_service",
    "DocumentChunk",
    "DocumentRAG",
]
