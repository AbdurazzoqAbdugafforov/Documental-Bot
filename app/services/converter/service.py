"""Working document conversions and PDF manipulation with input/output validation."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import List, Sequence

import fitz  # PyMuPDF
from docx import Document as DocxDocument
from openpyxl import load_workbook
from PIL import Image
from pypdf import PdfReader, PdfWriter

# Guard against decompression-bomb images exhausting container RAM (~512 MB)
Image.MAX_IMAGE_PIXELS = 25_000_000
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.exceptions import ConversionError, ValidationError
from app.core.logging import get_logger
from app.core.security import validate_file
from app.utils.files import (
    convert_via_libreoffice,
    find_unicode_font,
    parse_page_spec,
    parse_split_ranges,
)

logger = get_logger(__name__)

_FONT_REGISTERED: str | None = None


def _get_pdf_font() -> str:
    """Register a Unicode TTF font for ReportLab so Uzbek/Russian/English render properly."""
    global _FONT_REGISTERED
    if _FONT_REGISTERED:
        return _FONT_REGISTERED
    font_path = find_unicode_font()
    if font_path:
        try:
            pdfmetrics.registerFont(TTFont("DocuAIUnicode", str(font_path)))
            _FONT_REGISTERED = "DocuAIUnicode"
            return _FONT_REGISTERED
        except Exception as exc:
            logger.debug("font_register_failed", error=str(exc))
    _FONT_REGISTERED = "Helvetica"
    return _FONT_REGISTERED


def _escape_rl(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


class ConverterService:
    """Performs validated file format conversions and PDF operations (no AI dependency)."""

    # ------------------------------------------------------------------
    # PDF -> DOCX
    # ------------------------------------------------------------------
    def pdf_to_docx(self, pdf_path: Path, output_path: Path) -> Path:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Primary: pdf2docx preserves layout, tables, and images
        try:
            from pdf2docx import Converter  # type: ignore

            cv = Converter(str(pdf_path))
            try:
                cv.convert(str(output_path), start=0, end=None)
            finally:
                cv.close()
            if output_path.exists() and output_path.stat().st_size > 0:
                validate_file(output_path, allowed_extensions={".docx"})
                return output_path
        except Exception as exc:
            logger.warning("pdf2docx_fallback", error=str(exc))

        # Fallback: PyMuPDF text extraction into clean python-docx
        try:
            docx_doc = DocxDocument()
            with fitz.open(str(pdf_path)) as pdf:
                for idx, page in enumerate(pdf, start=1):
                    text = page.get_text("text")
                    if idx > 1:
                        docx_doc.add_page_break()
                    for para in text.split("\n\n"):
                        cleaned = para.strip()
                        if cleaned:
                            docx_doc.add_paragraph(cleaned)
            docx_doc.save(str(output_path))
            validate_file(output_path, allowed_extensions={".docx"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"PDF to DOCX conversion failed: {exc}") from exc

    # ------------------------------------------------------------------
    # DOCX -> PDF
    # ------------------------------------------------------------------
    def docx_to_pdf(self, docx_path: Path, output_path: Path) -> Path:
        validate_file(docx_path, allowed_extensions={".docx"})
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Primary: LibreOffice headless for full fidelity
        lo_out = convert_via_libreoffice(docx_path, output_path.parent, "pdf")
        if lo_out is not None and lo_out.exists():
            if lo_out.resolve() != output_path.resolve():
                shutil.move(str(lo_out), str(output_path))
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path

        # Fallback: Pure-Python ReportLab renderer with Unicode font support
        try:
            doc = DocxDocument(str(docx_path))
            font_name = _get_pdf_font()
            styles = getSampleStyleSheet()
            body_style = ParagraphStyle(
                "DocuBody",
                parent=styles["Normal"],
                fontName=font_name,
                fontSize=10.5,
                leading=15,
                spaceAfter=6,
            )
            heading_style = ParagraphStyle(
                "DocuHeading",
                parent=styles["Heading2"],
                fontName=font_name,
                fontSize=14,
                leading=18,
                spaceBefore=10,
                spaceAfter=6,
                textColor=colors.HexColor("#1F3A5F"),
            )

            story = []
            for p in doc.paragraphs:
                txt = p.text.strip()
                if not txt:
                    story.append(Spacer(1, 4))
                    continue
                style_name = (p.style.name or "").lower() if p.style else ""
                st = heading_style if "heading" in style_name or "title" in style_name else body_style
                story.append(Paragraph(_escape_rl(txt), st))

            for tbl in doc.tables:
                rows_data = [
                    [Paragraph(_escape_rl(cell.text.strip()), body_style) for cell in row.cells]
                    for row in tbl.rows
                ]
                if rows_data:
                    t = Table(rows_data, repeatRows=1)
                    t.setStyle(
                        TableStyle(
                            [
                                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF3F8")),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("PADDING", (0, 0), (-1, -1), 5),
                            ]
                        )
                    )
                    story.append(Spacer(1, 6))
                    story.append(t)
                    story.append(Spacer(1, 8))

            if not story:
                story.append(Paragraph(" ", body_style))

            pdf = SimpleDocTemplate(
                str(output_path),
                pagesize=A4,
                leftMargin=18 * mm,
                rightMargin=18 * mm,
                topMargin=18 * mm,
                bottomMargin=18 * mm,
            )
            pdf.build(story)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"DOCX to PDF conversion failed: {exc}") from exc

    # ------------------------------------------------------------------
    # PDF -> JPG
    # ------------------------------------------------------------------
    def pdf_to_jpg(
        self, pdf_path: Path, output_dir: Path, dpi: int = 150, max_pages: int = 100
    ) -> List[Path]:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        output_dir.mkdir(parents=True, exist_ok=True)
        outputs: List[Path] = []
        try:
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            with fitz.open(str(pdf_path)) as doc:
                if len(doc) > max_pages:
                    raise ValidationError(
                        f"PDF has {len(doc)} pages; max {max_pages} pages supported for JPG export."
                    )
                for idx, page in enumerate(doc, start=1):
                    pix = page.get_pixmap(matrix=mat, alpha=False)
                    out_file = output_dir / f"{pdf_path.stem}_page_{idx}.jpg"
                    pix.save(str(out_file), jpg_quality=90)
                    validate_file(out_file, allowed_extensions={".jpg"})
                    outputs.append(out_file)
        except ValidationError:
            raise
        except Exception as exc:
            raise ConversionError(f"PDF to JPG conversion failed: {exc}") from exc

        if not outputs:
            raise ConversionError("PDF contained no renderable pages.")
        return outputs

    # ------------------------------------------------------------------
    # JPG / PNG -> PDF
    # ------------------------------------------------------------------
    def image_to_pdf(self, image_path: Path, output_path: Path) -> Path:
        validate_file(
            image_path,
            allowed_extensions={".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tiff", ".tif"},
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with Image.open(image_path) as img:
                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    converted = img.convert("RGBA")
                    bg.paste(converted, mask=converted.split()[3])
                    rgb = bg
                else:
                    rgb = img.convert("RGB")
                rgb.save(str(output_path), "PDF", resolution=150.0)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"Image to PDF conversion failed: {exc}") from exc

    # ------------------------------------------------------------------
    # XLSX -> PDF
    # ------------------------------------------------------------------
    def xlsx_to_pdf(self, xlsx_path: Path, output_path: Path) -> Path:
        validate_file(xlsx_path, allowed_extensions={".xlsx"})
        output_path.parent.mkdir(parents=True, exist_ok=True)

        lo_out = convert_via_libreoffice(xlsx_path, output_path.parent, "pdf")
        if lo_out is not None and lo_out.exists():
            if lo_out.resolve() != output_path.resolve():
                shutil.move(str(lo_out), str(output_path))
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path

        # Fallback: openpyxl + ReportLab landscape table
        try:
            wb = load_workbook(str(xlsx_path), data_only=True)
            font_name = _get_pdf_font()
            styles = getSampleStyleSheet()
            cell_style = ParagraphStyle(
                "CellStyle",
                parent=styles["Normal"],
                fontName=font_name,
                fontSize=8.5,
                leading=11,
            )
            title_style = ParagraphStyle(
                "SheetTitle",
                parent=styles["Heading2"],
                fontName=font_name,
                fontSize=12,
                spaceAfter=6,
            )

            story = []
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows = list(ws.iter_rows(values_only=True))
                non_empty = [r for r in rows if any(c is not None and str(c).strip() != "" for c in r)]
                if not non_empty:
                    continue
                story.append(Paragraph(_escape_rl(sheet_name), title_style))
                max_cols = max(len(r) for r in non_empty)
                table_data = []
                for row in non_empty:
                    padded = list(row) + [""] * (max_cols - len(row))
                    table_data.append(
                        [Paragraph(_escape_rl("" if v is None else str(v)), cell_style) for v in padded]
                    )
                t = Table(table_data, repeatRows=1)
                t.setStyle(
                    TableStyle(
                        [
                            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EFF7")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("PADDING", (0, 0), (-1, -1), 4),
                        ]
                    )
                )
                story.append(t)
                story.append(Spacer(1, 12))

            if not story:
                story.append(Paragraph("Empty workbook", cell_style))

            pdf = SimpleDocTemplate(
                str(output_path),
                pagesize=landscape(A4),
                leftMargin=12 * mm,
                rightMargin=12 * mm,
                topMargin=12 * mm,
                bottomMargin=12 * mm,
            )
            pdf.build(story)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"XLSX to PDF conversion failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Merge PDFs
    # ------------------------------------------------------------------
    def merge_pdfs(self, pdf_paths: Sequence[Path], output_path: Path) -> Path:
        if len(pdf_paths) < 2:
            raise ValidationError("At least 2 PDF files are required to merge.")
        for p in pdf_paths:
            validate_file(p, allowed_extensions={".pdf"})
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            writer = PdfWriter()
            for p in pdf_paths:
                reader = PdfReader(str(p))
                for page in reader.pages:
                    writer.add_page(page)
            with output_path.open("wb") as f:
                writer.write(f)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"Merge PDF failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Split PDF
    # ------------------------------------------------------------------
    def split_pdf(self, pdf_path: Path, ranges_spec: str, output_dir: Path) -> List[Path]:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        output_dir.mkdir(parents=True, exist_ok=True)
        reader = PdfReader(str(pdf_path))
        total_pages = len(reader.pages)
        groups = parse_split_ranges(ranges_spec, total_pages)

        outputs: List[Path] = []
        try:
            for part_idx, page_indices in enumerate(groups, start=1):
                writer = PdfWriter()
                for idx in page_indices:
                    writer.add_page(reader.pages[idx])
                out_file = output_dir / f"{pdf_path.stem}_part_{part_idx}.pdf"
                with out_file.open("wb") as f:
                    writer.write(f)
                validate_file(out_file, allowed_extensions={".pdf"})
                outputs.append(out_file)
            return outputs
        except Exception as exc:
            raise ConversionError(f"Split PDF failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Compress PDF
    # ------------------------------------------------------------------
    def compress_pdf(self, pdf_path: Path, output_path: Path) -> tuple[Path, int, int]:
        """Compress PDF streams & metadata. Returns (output_path, original_bytes, compressed_bytes)."""
        validate_file(pdf_path, allowed_extensions={".pdf"})
        output_path.parent.mkdir(parents=True, exist_ok=True)
        orig_size = pdf_path.stat().st_size
        try:
            with fitz.open(str(pdf_path)) as doc:
                doc.save(
                    str(output_path),
                    garbage=4,
                    deflate=True,
                    clean=True,
                )
            validate_file(output_path, allowed_extensions={".pdf"})
            new_size = output_path.stat().st_size
            return output_path, orig_size, new_size
        except Exception as exc:
            raise ConversionError(f"Compress PDF failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Rotate PDF
    # ------------------------------------------------------------------
    def rotate_pdf(self, pdf_path: Path, angle: int, output_path: Path) -> Path:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        if angle not in (90, 180, 270, -90):
            raise ValidationError("Rotation angle must be 90, 180, or 270 degrees.")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            reader = PdfReader(str(pdf_path))
            writer = PdfWriter()
            for page in reader.pages:
                page.rotate(angle)
                writer.add_page(page)
            with output_path.open("wb") as f:
                writer.write(f)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"Rotate PDF failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Extract Pages
    # ------------------------------------------------------------------
    def extract_pages(self, pdf_path: Path, pages_spec: str, output_path: Path) -> Path:
        validate_file(pdf_path, allowed_extensions={".pdf"})
        output_path.parent.mkdir(parents=True, exist_ok=True)
        reader = PdfReader(str(pdf_path))
        indices = parse_page_spec(pages_spec, len(reader.pages))
        try:
            writer = PdfWriter()
            for idx in indices:
                writer.add_page(reader.pages[idx])
            with output_path.open("wb") as f:
                writer.write(f)
            validate_file(output_path, allowed_extensions={".pdf"})
            return output_path
        except Exception as exc:
            raise ConversionError(f"Extract pages failed: {exc}") from exc
