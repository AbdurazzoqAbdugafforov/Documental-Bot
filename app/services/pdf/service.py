"""AI PDF Assistant: summarization, grounded Q&A, key points, entities, explanations, multi-doc analysis."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

import fitz  # PyMuPDF

from app.core.exceptions import ValidationError
from app.core.security import validate_file
from app.services.ai.base import AIResponse
from app.services.ai.manager import AIService, get_ai_service
from app.services.ai.rag import DocumentChunk, DocumentRAG, chunk_pages

LANGUAGE_NAMES = {"uz": "Uzbek", "ru": "Russian", "en": "English"}


class PDFService:
    """Handles PDF text extraction and AI-powered document analysis."""

    def __init__(self, ai_service: Optional[AIService] = None) -> None:
        self.ai_service = ai_service or get_ai_service()

    @staticmethod
    def extract_pages(pdf_path: Path) -> List[tuple[int, str]]:
        """Extract text from each page of a PDF as (1-based page_num, text)."""
        validate_file(pdf_path, allowed_extensions={".pdf"})
        pages: List[tuple[int, str]] = []
        with fitz.open(str(pdf_path)) as doc:
            for idx, page in enumerate(doc, start=1):
                text = page.get_text("text").strip()
                pages.append((idx, text))
        return pages

    @staticmethod
    def get_page_count(pdf_path: Path) -> int:
        with fitz.open(str(pdf_path)) as doc:
            return len(doc)

    @staticmethod
    def _pages_to_text(pages: Sequence[tuple[int, str]], max_chars: int = 24000) -> str:
        parts = [f"[Page {num}]\n{txt}" for num, txt in pages if txt]
        full = "\n\n".join(parts).strip()
        if not full:
            raise ValidationError(
                "No selectable text found in PDF. If this is a scanned PDF, please use the OCR Scanner first."
            )
        if len(full) <= max_chars:
            return full
        return full[:max_chars] + "\n\n[...document truncated for length...]"

    async def build_rag(self, pdf_path: Path, source_name: Optional[str] = None) -> tuple[DocumentRAG, int]:
        """Extract pages, chunk them, build RAG index, and return (rag, page_count)."""
        pages = self.extract_pages(pdf_path)
        non_empty = [(n, t) for n, t in pages if t]
        if not non_empty:
            raise ValidationError(
                "No selectable text found in PDF. Please use OCR Scanner for scanned documents."
            )
        chunks = chunk_pages(non_empty, source_name=source_name or pdf_path.name)
        rag = DocumentRAG(chunks=chunks, ai_service=self.ai_service)
        await rag.build_index()
        return rag, len(pages)

    async def summarize(
        self,
        pdf_path: Path,
        length: str = "medium",
        lang: str = "en",
    ) -> AIResponse:
        """Generate a short, medium, or detailed summary grounded in the PDF."""
        pages = self.extract_pages(pdf_path)
        text = self._pages_to_text(pages, max_chars=28000)
        lang_name = LANGUAGE_NAMES.get(lang, "English")

        length_instructions = {
            "short": "Write a concise executive summary in 4-6 sentences (approx. 100-150 words).",
            "medium": "Write a well-structured summary with an overview paragraph and 5-8 bullet points (approx. 250-400 words).",
            "detailed": "Write a comprehensive section-by-section summary covering all major arguments, data, and conclusions (approx. 500-900 words).",
        }.get(length, "Write a clear, well-structured medium-length summary.")

        system_prompt = (
            "You are DocuAI, an expert document analyst. "
            "Summarize ONLY the facts explicitly stated in the provided PDF text. "
            "Never invent or fabricate information not present in the document. "
            f"Respond in {lang_name}."
        )
        prompt = f"{length_instructions}\n\nDOCUMENT TEXT:\n{text}"
        return await self.ai_service.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=0.2,
            max_tokens=2048,
        )

    async def extract_key_points(self, pdf_path: Path, lang: str = "en") -> AIResponse:
        """Extract structured key takeaways from the PDF."""
        pages = self.extract_pages(pdf_path)
        text = self._pages_to_text(pages)
        lang_name = LANGUAGE_NAMES.get(lang, "English")

        system_prompt = (
            "You are DocuAI. Extract the most important key points, decisions, and takeaways "
            "as a clean numbered or bulleted list. Only include facts explicitly in the document. "
            f"Respond in {lang_name}."
        )
        prompt = f"Extract all key points from this document:\n\n{text}"
        return await self.ai_service.generate(prompt=prompt, system_prompt=system_prompt)

    async def extract_entities(self, pdf_path: Path, lang: str = "en") -> AIResponse:
        """Extract names, dates, numbers, monetary amounts, and organizations."""
        pages = self.extract_pages(pdf_path)
        text = self._pages_to_text(pages)
        lang_name = LANGUAGE_NAMES.get(lang, "English")

        system_prompt = (
            "You are DocuAI. Extract factual entities from the document grouped clearly under:\n"
            "1. People & Names\n2. Organizations & Places\n3. Dates & Deadlines\n4. Key Numbers, Metrics & Amounts\n"
            "Only include items explicitly present in the document. If a category has none, state 'None found'. "
            f"Respond in {lang_name}."
        )
        prompt = f"Extract all names, dates, numbers, and key entities from:\n\n{text}"
        return await self.ai_service.generate(prompt=prompt, system_prompt=system_prompt, temperature=0.1)

    async def explain_difficult_text(
        self,
        text: Optional[str] = None,
        pdf_path: Optional[Path] = None,
        lang: str = "en",
    ) -> AIResponse:
        """Explain complex legal, technical, or academic text in plain language."""
        if pdf_path is not None:
            pages = self.extract_pages(pdf_path)
            content = self._pages_to_text(pages, max_chars=18000)
        elif text and text.strip():
            content = text.strip()[:18000]
        else:
            raise ValidationError("Please provide text or a PDF document to explain.")

        lang_name = LANGUAGE_NAMES.get(lang, "English")
        system_prompt = (
            "You are DocuAI, a clear and patient educator. "
            "Explain the provided difficult/technical text in simple, easy-to-understand language. "
            "Define jargon, break down complex clauses, and stay 100% faithful to the original meaning. "
            f"Respond in {lang_name}."
        )
        prompt = f"Explain the following text clearly:\n\n{content}"
        return await self.ai_service.generate(prompt=prompt, system_prompt=system_prompt)

    async def analyze_multiple_documents(
        self,
        pdf_paths: Sequence[Path],
        lang: str = "en",
        focus_question: Optional[str] = None,
    ) -> AIResponse:
        """Compare and synthesize multiple PDF documents together."""
        if len(pdf_paths) < 2:
            raise ValidationError("At least 2 PDF documents are required for multi-document analysis.")

        all_chunks: List[DocumentChunk] = []
        doc_blocks: List[str] = []
        per_doc_budget = max(3000, 24000 // len(pdf_paths))

        for path in pdf_paths:
            pages = self.extract_pages(path)
            chunks = chunk_pages([(n, t) for n, t in pages if t], source_name=path.name)
            all_chunks.extend(chunks)
            snippet = self._pages_to_text(pages, max_chars=per_doc_budget)
            doc_blocks.append(f"=== DOCUMENT: {path.name} ===\n{snippet}")

        if focus_question:
            rag = DocumentRAG(chunks=all_chunks, ai_service=self.ai_service)
            await rag.build_index()
            return await rag.answer_question(focus_question, response_language=lang, top_k=8)

        lang_name = LANGUAGE_NAMES.get(lang, "English")
        system_prompt = (
            "You are DocuAI. Analyze and compare all provided documents. "
            "Produce: (1) Brief overview of each document, (2) Common themes & overlaps, "
            "(3) Key differences or contradictions, (4) Combined conclusions. "
            "Never invent facts absent from the documents. "
            f"Respond in {lang_name}."
        )
        prompt = "\n\n".join(doc_blocks)
        return await self.ai_service.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=0.2,
            max_tokens=2200,
        )
