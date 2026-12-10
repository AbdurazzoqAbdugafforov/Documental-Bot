"""AI Document Generator service producing styled DOCX and PDF files."""

from app.services.generator.service import DOCUMENT_TYPES, DocumentGeneratorService

__all__ = ["DocumentGeneratorService", "DOCUMENT_TYPES"]
