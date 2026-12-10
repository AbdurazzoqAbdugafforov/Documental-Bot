"""Domain-specific exception hierarchy for DocuAI."""

from __future__ import annotations


class DocuAIError(Exception):
    """Base exception for all DocuAI errors."""

    def __init__(self, message: str, user_message_key: str | None = None) -> None:
        super().__init__(message)
        self.user_message_key = user_message_key


class ValidationError(DocuAIError):
    """Raised when input or file validation fails."""


class SecurityError(DocuAIError):
    """Raised on security violations (ownership, forbidden file, path traversal)."""


class RateLimitError(DocuAIError):
    """Raised when a user exceeds their rate limit."""


class QuotaExceededError(DocuAIError):
    """Raised when a user exceeds their daily subscription quota."""


class AIUnavailableError(DocuAIError):
    """Raised when no AI provider is available or all providers fail."""


class ConversionError(DocuAIError):
    """Raised when document conversion fails."""


class OCRError(DocuAIError):
    """Raised when OCR extraction fails or Tesseract is missing."""


class ExternalDependencyError(DocuAIError):
    """Raised when an external binary (LibreOffice, Tesseract) is unavailable."""
