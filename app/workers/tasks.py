"""Celery background tasks for document conversion, OCR, and temp storage cleanup."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from app.core.logging import get_logger
from app.core.security import cleanup_expired_temp_files
from app.services.converter.service import ConverterService
from app.services.ocr.service import OCRService
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="app.workers.tasks.cleanup_temp_files_task")
def cleanup_temp_files_task(ttl_minutes: int | None = None) -> Dict[str, int]:
    """Remove expired temporary files and working directories."""
    removed = cleanup_expired_temp_files(ttl_minutes=ttl_minutes)
    logger.info("temp_cleanup_completed", removed_entries=removed)
    return {"removed": removed}


@celery_app.task(name="app.workers.tasks.convert_file_task")
def convert_file_task(
    operation: str,
    input_paths: List[str],
    output_target: str,
    params: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Execute a document conversion or PDF manipulation job in a Celery worker."""
    converter = ConverterService()
    params = params or {}
    in_paths = [Path(p) for p in input_paths]
    out = Path(output_target)

    if operation == "pdf_to_docx":
        res = converter.pdf_to_docx(in_paths[0], out)
        return {"outputs": [str(res)]}
    if operation == "docx_to_pdf":
        res = converter.docx_to_pdf(in_paths[0], out)
        return {"outputs": [str(res)]}
    if operation == "pdf_to_jpg":
        res_list = converter.pdf_to_jpg(in_paths[0], out, dpi=int(params.get("dpi", 150)))
        return {"outputs": [str(p) for p in res_list]}
    if operation in ("jpg_to_pdf", "png_to_pdf", "image_to_pdf"):
        res = converter.image_to_pdf(in_paths[0], out)
        return {"outputs": [str(res)]}
    if operation == "xlsx_to_pdf":
        res = converter.xlsx_to_pdf(in_paths[0], out)
        return {"outputs": [str(res)]}
    if operation == "merge_pdf":
        res = converter.merge_pdfs(in_paths, out)
        return {"outputs": [str(res)]}
    if operation == "split_pdf":
        res_list = converter.split_pdf(in_paths[0], str(params.get("ranges", "all")), out)
        return {"outputs": [str(p) for p in res_list]}
    if operation == "compress_pdf":
        res, orig_b, new_b = converter.compress_pdf(in_paths[0], out)
        return {"outputs": [str(res)], "original_bytes": orig_b, "compressed_bytes": new_b}
    if operation == "rotate_pdf":
        res = converter.rotate_pdf(in_paths[0], int(params.get("angle", 90)), out)
        return {"outputs": [str(res)]}
    if operation == "extract_pages":
        res = converter.extract_pages(in_paths[0], str(params.get("pages", "1")), out)
        return {"outputs": [str(res)]}

    raise ValueError(f"Unsupported conversion operation: {operation}")


@celery_app.task(name="app.workers.tasks.ocr_task")
def ocr_task(
    mode: str,
    input_path: str,
    output_path: str | None = None,
    lang: str = "all",
) -> Dict[str, Any]:
    """Execute OCR extraction in a Celery worker."""
    ocr = OCRService()
    in_p = Path(input_path)

    if mode == "img_to_text":
        text = ocr.image_to_text(in_p, lang=lang)
        return {"text": text}
    if mode == "pdf_to_text":
        text = ocr.scanned_pdf_to_text(in_p, lang=lang)
        return {"text": text}
    if mode == "img_to_docx":
        assert output_path is not None
        out_p, text = ocr.image_to_docx(in_p, Path(output_path), lang=lang)
        return {"output": str(out_p), "text": text}
    if mode == "table_extract":
        assert output_path is not None
        rows, out_p = ocr.extract_table_from_image(in_p, Path(output_path), lang=lang)
        return {"output": str(out_p), "rows": rows}

    raise ValueError(f"Unsupported OCR mode: {mode}")
