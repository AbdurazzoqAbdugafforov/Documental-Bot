"""AI Translator: text and document translation preserving DOCX/PDF structure and page selection."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Tuple

import fitz  # PyMuPDF
from docx import Document as DocxDocument

from app.core.exceptions import ValidationError
from app.core.security import validate_file
from app.services.ai.base import AIResponse
from app.services.ai.manager import AIService, get_ai_service
from app.services.converter.service import ConverterService
from app.utils.files import parse_page_spec

TARGET_LANGUAGES = {
    "uz": "Uzbek",
    "en": "English",
    "ru": "Russian",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "tr": "Turkish",
    "ar": "Arabic",
    "zh": "Chinese",
}


class TranslatorService:
    """Translates text and DOCX/PDF/TXT files while preserving document structure."""

    def __init__(self, ai_service: Optional[AIService] = None) -> None:
        self.ai_service = ai_service or get_ai_service()
        self.converter = ConverterService()

    @staticmethod
    def resolve_language_name(code_or_name: str) -> str:
        return TARGET_LANGUAGES.get(code_or_name.strip().lower(), code_or_name.strip())

    async def translate_text(
        self,
        text: str,
        target_language: str,
        source_language: str = "auto",
    ) -> AIResponse:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValidationError("Text to translate cannot be empty.")

        target_name = self.resolve_language_name(target_language)
        source_clause = (
            "auto-detect the source language"
            if source_language == "auto"
            else f"translate from {self.resolve_language_name(source_language)}"
        )
        system_prompt = (
            f"You are a professional translator. {source_clause.capitalize()} and translate "
            f"accurately into {target_name}. Preserve formatting, paragraph breaks, lists, numbers, "
            "and technical terms. Output ONLY the translated text without commentary."
        )
        return await self.ai_service.generate(
            prompt=cleaned,
            system_prompt=system_prompt,
            temperature=0.1,
            max_tokens=3000,
        )

    async def translate_document(
        self,
        file_path: Path,
        target_language: str,
        output_dir: Path,
        pages_spec: Optional[str] = None,
    ) -> Tuple[Path, str, int]:
        """
        Translate a DOCX, PDF, or TXT document preserving structure.
        Returns (output_path, provider_used, total_tokens).
        """
        validate_file(file_path, allowed_extensions={".docx", ".pdf", ".txt"})
        output_dir.mkdir(parents=True, exist_ok=True)
        ext = file_path.suffix.lower()
        target_code = target_language.strip().lower()[:10]

        if ext == ".docx":
            return await self._translate_docx(file_path, target_language, output_dir, target_code)
        if ext == ".pdf":
            return await self._translate_pdf(
                file_path, target_language, output_dir, target_code, pages_spec
            )
        return await self._translate_txt(file_path, target_language, output_dir, target_code)

    async def _translate_docx(
        self, file_path: Path, target_language: str, output_dir: Path, target_code: str
    ) -> Tuple[Path, str, int]:
        doc = DocxDocument(str(file_path))
        total_tokens = 0
        provider = "unknown"

        # Batch paragraphs to reduce API calls while preserving exact paragraph mapping
        non_empty_paras = [p for p in doc.paragraphs if p.text.strip()]
        batch_size = 12
        for i in range(0, len(non_empty_paras), batch_size):
            batch = non_empty_paras[i : i + batch_size]
            joined = "\n<<<SEP>>>\n".join(p.text for p in batch)
            resp = await self.translate_text(
                f"Translate each segment separated by <<<SEP>>> and keep the exact same <<<SEP>>> separators:\n\n{joined}",
                target_language=target_language,
            )
            provider = resp.provider
            total_tokens += resp.tokens_used
            parts = [seg.strip() for seg in resp.content.split("<<<SEP>>>")]
            if len(parts) == len(batch):
                for para, translated in zip(batch, parts):
                    para.text = translated
            else:
                # Safe fallback: translate individually if delimiter count drifted
                for para in batch:
                    single = await self.translate_text(para.text, target_language=target_language)
                    provider = single.provider
                    total_tokens += single.tokens_used
                    para.text = single.content

        # Translate table cells in-place
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    if cell.text.strip():
                        resp = await self.translate_text(cell.text, target_language=target_language)
                        provider = resp.provider
                        total_tokens += resp.tokens_used
                        cell.text = resp.content

        out_path = output_dir / f"{file_path.stem}_{target_code}.docx"
        doc.save(str(out_path))
        validate_file(out_path, allowed_extensions={".docx"})
        return out_path, provider, total_tokens

    async def _translate_pdf(
        self,
        file_path: Path,
        target_language: str,
        output_dir: Path,
        target_code: str,
        pages_spec: Optional[str],
    ) -> Tuple[Path, str, int]:
        with fitz.open(str(file_path)) as pdf:
            total_pages = len(pdf)
            indices = (
                parse_page_spec(pages_spec, total_pages)
                if pages_spec and pages_spec.strip().lower() not in ("", "all")
                else list(range(total_pages))
            )
            page_texts: List[Tuple[int, str]] = [
                (idx + 1, pdf[idx].get_text("text").strip()) for idx in indices
            ]

        if not any(txt for _, txt in page_texts):
            raise ValidationError("No extractable text found in selected PDF pages.")

        docx_doc = DocxDocument()
        total_tokens = 0
        provider = "unknown"

        for i, (page_num, text) in enumerate(page_texts):
            if i > 0:
                docx_doc.add_page_break()
            docx_doc.add_heading(f"Page {page_num}", level=2)
            if not text:
                continue
            resp = await self.translate_text(text, target_language=target_language)
            provider = resp.provider
            total_tokens += resp.tokens_used
            for para in resp.content.split("\n\n"):
                cleaned = para.strip()
                if cleaned:
                    docx_doc.add_paragraph(cleaned)

        temp_docx = output_dir / f"{file_path.stem}_{target_code}.docx"
        docx_doc.save(str(temp_docx))
        out_pdf = output_dir / f"{file_path.stem}_{target_code}.pdf"
        self.converter.docx_to_pdf(temp_docx, out_pdf)
        return out_pdf, provider, total_tokens

    async def _translate_txt(
        self, file_path: Path, target_language: str, output_dir: Path, target_code: str
    ) -> Tuple[Path, str, int]:
        raw = file_path.read_text(encoding="utf-8", errors="replace").strip()
        if not raw:
            raise ValidationError("Text file is empty.")
        resp = await self.translate_text(raw, target_language=target_language)
        out_path = output_dir / f"{file_path.stem}_{target_code}.txt"
        out_path.write_text(resp.content, encoding="utf-8")
        validate_file(out_path, allowed_extensions={".txt"})
        return out_path, resp.provider, resp.tokens_used
