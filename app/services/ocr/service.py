"""Multi-language OCR Scanner: Image->Text, Scanned PDF->Text, Image->DOCX, Table Extraction."""

from __future__ import annotations

import os
import shutil
from collections import defaultdict
from pathlib import Path
from typing import List, Optional, Tuple

import fitz  # PyMuPDF
import pytesseract
from docx import Document as DocxDocument
from openpyxl import Workbook
from PIL import Image, ImageFilter, ImageOps

# Guard against decompression-bomb images exhausting container RAM
Image.MAX_IMAGE_PIXELS = 25_000_000

from app.core.config import get_settings
from app.core.exceptions import ExternalDependencyError, OCRError
from app.core.logging import get_logger
from app.core.security import validate_file

logger = get_logger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tiff", ".tif"}

OCR_LANG_MAP = {
    "all": "uzb+eng+rus",
    "uz": "uzb+uzb_cyrl",
    "en": "eng",
    "ru": "rus",
}


class OCRService:
    """Tesseract-backed OCR with image preprocessing and multi-language fallback."""

    def __init__(self) -> None:
        self._configure_tesseract()

    @staticmethod
    def _configure_tesseract() -> Optional[str]:
        settings = get_settings()
        if settings.tessdata_prefix:
            os.environ["TESSDATA_PREFIX"] = settings.tessdata_prefix

        cmd = settings.tesseract_cmd
        if cmd and Path(cmd).exists():
            pytesseract.pytesseract.tesseract_cmd = cmd
            return cmd

        found = shutil.which("tesseract")
        if found:
            pytesseract.pytesseract.tesseract_cmd = found
            return found

        win_candidates = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        ]
        for path in win_candidates:
            if Path(path).exists():
                pytesseract.pytesseract.tesseract_cmd = path
                return path
        return None

    def is_available(self) -> bool:
        try:
            self._configure_tesseract()
            pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False

    def get_installed_languages(self) -> List[str]:
        try:
            self._configure_tesseract()
            return list(pytesseract.get_languages(config=""))
        except Exception:
            return []

    def _resolve_lang(self, requested: str) -> str:
        """Filter requested Tesseract language codes against installed tessdata."""
        if not self.is_available():
            raise ExternalDependencyError(
                "Tesseract OCR is not installed. Please install Tesseract OCR and language packs "
                "(uzb, eng, rus). See README.md for Windows and Docker instructions."
            )
        mapped = OCR_LANG_MAP.get(requested.lower(), requested)
        installed = set(self.get_installed_languages())
        if not installed:
            return mapped

        parts = [p.strip() for p in mapped.split("+") if p.strip()]
        available = [p for p in parts if p in installed]
        if available:
            return "+".join(available)
        if "eng" in installed:
            logger.warning("ocr_lang_fallback_to_eng", requested=mapped, installed=sorted(installed))
            return "eng"
        return next(iter(installed))

    @staticmethod
    def _preprocess(img: Image.Image) -> Image.Image:
        """Enhance image contrast and clarity for better OCR accuracy."""
        gray = ImageOps.grayscale(img)
        enhanced = ImageOps.autocontrast(gray)
        # Upscale small images slightly for sharper character edges
        w, h = enhanced.size
        if max(w, h) < 1200:
            enhanced = enhanced.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
        return enhanced.filter(ImageFilter.SHARPEN)

    def image_to_text(self, image_path: Path, lang: str = "all") -> str:
        validate_file(image_path, allowed_extensions=IMAGE_EXTENSIONS)
        resolved_lang = self._resolve_lang(lang)
        try:
            with Image.open(image_path) as img:
                processed = self._preprocess(img)
                text = pytesseract.image_to_string(
                    processed, lang=resolved_lang, config="--oem 3 --psm 6"
                )
            return text.strip()
        except ExternalDependencyError:
            raise
        except Exception as exc:
            raise OCRError(f"Image OCR failed: {exc}") from exc

    def scanned_pdf_to_text(
        self, pdf_path: Path, lang: str = "all", dpi: int = 200, max_pages: int = 50
    ) -> str:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        resolved_lang = self._resolve_lang(lang)
        pages_out: List[str] = []
        try:
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            with fitz.open(str(pdf_path)) as doc:
                if len(doc) > max_pages:
                    raise OCRError(
                        f"Scanned PDF has {len(doc)} pages; OCR supports up to {max_pages} pages per request."
                    )
                for idx, page in enumerate(doc, start=1):
                    # Render page as image and OCR it
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    processed = self._preprocess(img)
                    page_text = pytesseract.image_to_string(
                        processed, lang=resolved_lang, config="--oem 3 --psm 6"
                    ).strip()
                    if not page_text:
                        # Fall back to embedded PDF text if present
                        page_text = page.get_text("text").strip()
                    pages_out.append(f"--- Page {idx} ---\n{page_text}")
            return "\n\n".join(pages_out).strip()
        except ExternalDependencyError:
            raise
        except Exception as exc:
            raise OCRError(f"Scanned PDF OCR failed: {exc}") from exc

    def image_to_docx(self, image_path: Path, output_path: Path, lang: str = "all") -> Tuple[Path, str]:
        text = self.image_to_text(image_path, lang=lang)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc = DocxDocument()
        doc.add_heading(image_path.stem, level=1)
        for block in text.split("\n\n"):
            cleaned = block.strip()
            if cleaned:
                doc.add_paragraph(cleaned)
        doc.save(str(output_path))
        validate_file(output_path, allowed_extensions={".docx"})
        return output_path, text

    def extract_table_from_image(
        self, image_path: Path, output_xlsx: Path, lang: str = "all"
    ) -> Tuple[List[List[str]], Path]:
        """
        Extract tabular data from an image using Tesseract word bounding boxes
        clustered into horizontal rows and aligned columns.
        """
        validate_file(image_path, allowed_extensions=IMAGE_EXTENSIONS)
        resolved_lang = self._resolve_lang(lang)
        try:
            with Image.open(image_path) as img:
                processed = self._preprocess(img)
                data = pytesseract.image_to_data(
                    processed,
                    lang=resolved_lang,
                    output_type=pytesseract.Output.DICT,
                    config="--oem 3 --psm 6",
                )
        except ExternalDependencyError:
            raise
        except Exception as exc:
            raise OCRError(f"Table OCR failed: {exc}") from exc

        words = []
        n = len(data.get("text", []))
        for i in range(n):
            txt = (data["text"][i] or "").strip()
            conf = int(float(data["conf"][i])) if str(data["conf"][i]) not in ("", "-1") else -1
            if txt and conf >= 20:
                words.append(
                    {
                        "text": txt,
                        "left": int(data["left"][i]),
                        "top": int(data["top"][i]),
                        "height": max(10, int(data["height"][i])),
                    }
                )

        if not words:
            return [], output_xlsx

        # Cluster words into rows based on vertical proximity
        words.sort(key=lambda w: (w["top"], w["left"]))
        rows_raw: List[List[dict]] = []
        for w in words:
            if not rows_raw:
                rows_raw.append([w])
                continue
            prev_row = rows_raw[-1]
            avg_top = sum(x["top"] for x in prev_row) / len(prev_row)
            tol = max(14, int(prev_row[0]["height"] * 0.7))
            if abs(w["top"] - avg_top) <= tol:
                prev_row.append(w)
            else:
                rows_raw.append([w])

        # Split each row into cells when horizontal gap is significant
        table_rows: List[List[str]] = []
        for row in rows_raw:
            row.sort(key=lambda w: w["left"])
            cells: List[str] = []
            current_cell = [row[0]["text"]]
            for prev, cur in zip(row, row[1:]):
                gap = cur["left"] - prev["left"]
                threshold = max(45, len(prev["text"]) * 18)
                if gap > threshold:
                    cells.append(" ".join(current_cell))
                    current_cell = [cur["text"]]
                else:
                    current_cell.append(cur["text"])
            cells.append(" ".join(current_cell))
            table_rows.append(cells)

        # Normalize column count and save XLSX
        max_cols = max(len(r) for r in table_rows)
        normalized = [r + [""] * (max_cols - len(r)) for r in table_rows]

        output_xlsx.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "Extracted Table"
        for row in normalized:
            ws.append(row)
        wb.save(str(output_xlsx))
        validate_file(output_xlsx, allowed_extensions={".xlsx"})
        return normalized, output_xlsx
