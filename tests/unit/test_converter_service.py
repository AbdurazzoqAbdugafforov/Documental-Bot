"""Unit tests for all File Converter & PDF manipulation operations."""

from __future__ import annotations

from pathlib import Path

from docx import Document as DocxDocument
from openpyxl import Workbook
from PIL import Image
from pypdf import PdfReader

from app.services.converter.service import ConverterService


def _make_sample_docx(path: Path) -> Path:
    doc = DocxDocument()
    doc.add_heading("DocuAI Test Report", level=1)
    doc.add_paragraph("Salom Dunyo! Привет мир! Hello World!")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Metric"
    tbl.cell(0, 1).text = "Value"
    tbl.cell(1, 0).text = "Revenue"
    tbl.cell(1, 1).text = "$50,000"
    doc.save(str(path))
    return path


def _make_sample_xlsx(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Department", "Q1", "Q2"])
    ws.append(["Engineering", 12000, 15000])
    ws.append(["Operations", 8000, 9500])
    wb.save(str(path))
    return path


def _make_sample_image(path: Path, fmt: str) -> Path:
    img = Image.new("RGB", (400, 250), color=(40, 120, 200))
    img.save(str(path), format=fmt)
    return path


def test_docx_to_pdf_and_pdf_to_docx_and_pdf_to_jpg(tmp_path: Path):
    svc = ConverterService()
    docx_in = _make_sample_docx(tmp_path / "sample.docx")

    pdf_out = svc.docx_to_pdf(docx_in, tmp_path / "sample.pdf")
    assert pdf_out.exists() and pdf_out.stat().st_size > 500
    assert len(PdfReader(str(pdf_out)).pages) >= 1

    docx_roundtrip = svc.pdf_to_docx(pdf_out, tmp_path / "roundtrip.docx")
    assert docx_roundtrip.exists() and docx_roundtrip.stat().st_size > 1000

    jpgs = svc.pdf_to_jpg(pdf_out, tmp_path / "jpgs")
    assert len(jpgs) >= 1
    assert jpgs[0].suffix == ".jpg"


def test_jpg_and_png_and_xlsx_to_pdf(tmp_path: Path):
    svc = ConverterService()

    jpg = _make_sample_image(tmp_path / "pic.jpg", "JPEG")
    png = _make_sample_image(tmp_path / "pic.png", "PNG")
    xlsx = _make_sample_xlsx(tmp_path / "sheet.xlsx")

    pdf_from_jpg = svc.image_to_pdf(jpg, tmp_path / "from_jpg.pdf")
    pdf_from_png = svc.image_to_pdf(png, tmp_path / "from_png.pdf")
    pdf_from_xlsx = svc.xlsx_to_pdf(xlsx, tmp_path / "from_xlsx.pdf")

    assert len(PdfReader(str(pdf_from_jpg)).pages) == 1
    assert len(PdfReader(str(pdf_from_png)).pages) == 1
    assert len(PdfReader(str(pdf_from_xlsx)).pages) >= 1


def test_merge_split_compress_rotate_extract_pdf(tmp_path: Path):
    svc = ConverterService()
    p1 = svc.image_to_pdf(_make_sample_image(tmp_path / "a.png", "PNG"), tmp_path / "a.pdf")
    p2 = svc.image_to_pdf(_make_sample_image(tmp_path / "b.png", "PNG"), tmp_path / "b.pdf")
    p3 = svc.image_to_pdf(_make_sample_image(tmp_path / "c.png", "PNG"), tmp_path / "c.pdf")

    merged = svc.merge_pdfs([p1, p2, p3], tmp_path / "merged.pdf")
    assert len(PdfReader(str(merged)).pages) == 3

    parts = svc.split_pdf(merged, "1-2, 3", tmp_path / "split")
    assert len(parts) == 2
    assert len(PdfReader(str(parts[0])).pages) == 2
    assert len(PdfReader(str(parts[1])).pages) == 1

    extracted = svc.extract_pages(merged, "1, 3", tmp_path / "extracted.pdf")
    assert len(PdfReader(str(extracted)).pages) == 2

    rotated = svc.rotate_pdf(merged, 90, tmp_path / "rotated.pdf")
    assert PdfReader(str(rotated)).pages[0].rotation == 90

    compressed, orig_b, new_b = svc.compress_pdf(merged, tmp_path / "compressed.pdf")
    assert compressed.exists()
    assert orig_b > 0 and new_b > 0
