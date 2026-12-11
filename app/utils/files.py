"""Page range parsing and document rendering helpers."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

from app.core.config import get_settings
from app.core.exceptions import ValidationError


def parse_page_spec(spec: str, total_pages: int) -> List[int]:
    """
    Parse a 1-indexed page specification like '1, 3-5, 8' into sorted unique
    0-based page indices validated against `total_pages`.
    """
    if total_pages <= 0:
        raise ValidationError("Document has no pages.")
    if len(spec) > 500:
        raise ValidationError("Page specification is too long.")
    raw = spec.strip().lower()
    if raw in ("all", "*"):
        return list(range(total_pages))

    indices: list[int] = []
    seen: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if not (bounds[0].strip().isdigit() and bounds[1].strip().isdigit()):
                raise ValidationError(f"Invalid page range: '{part}'")
            start, end = int(bounds[0].strip()), int(bounds[1].strip())
            if start < 1 or end > total_pages or start > end:
                raise ValidationError(
                    f"Page range '{part}' is out of bounds (document has {total_pages} pages)."
                )
            for p in range(start - 1, end):
                if p not in seen:
                    seen.add(p)
                    indices.append(p)
        else:
            if not part.isdigit():
                raise ValidationError(f"Invalid page number: '{part}'")
            p = int(part)
            if p < 1 or p > total_pages:
                raise ValidationError(
                    f"Page {p} is out of bounds (document has {total_pages} pages)."
                )
            if (p - 1) not in seen:
                seen.add(p - 1)
                indices.append(p - 1)

    if not indices:
        raise ValidationError("No valid pages specified.")
    return indices


def parse_split_ranges(spec: str, total_pages: int, max_parts: int = 100) -> List[List[int]]:
    """
    Parse split ranges like '1-3, 4-6' or 'all' into groups of 0-based page indices.
    """
    if len(spec) > 500:
        raise ValidationError("Split specification is too long.")
    raw = spec.strip().lower()
    if raw == "all":
        if total_pages > max_parts:
            raise ValidationError(
                f"Cannot split all {total_pages} pages individually (max {max_parts} parts). "
                "Please specify ranges like '1-10, 11-20'."
            )
        return [[i] for i in range(total_pages)]

    groups: List[List[int]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        groups.append(parse_page_spec(part, total_pages))
        if len(groups) > max_parts:
            raise ValidationError(f"Too many split parts (max {max_parts}).")
    if not groups:
        raise ValidationError("No valid split ranges provided.")
    return groups


def find_libreoffice() -> Optional[str]:
    """Locate LibreOffice headless executable on Windows or Linux."""
    configured = get_settings().libreoffice_cmd
    if configured and Path(configured).exists():
        return configured

    for candidate in ("soffice", "libreoffice"):
        found = shutil.which(candidate)
        if found:
            return found

    win_candidates = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    for path in win_candidates:
        if Path(path).exists():
            return path
    return None


def convert_via_libreoffice(input_path: Path, output_dir: Path, target_ext: str) -> Optional[Path]:
    """Run LibreOffice headless conversion if available; return output path or None."""
    soffice = find_libreoffice()
    if not soffice:
        return None

    output_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        soffice,
        "--headless",
        "--nologo",
        "--nofirststartwizard",
        "--convert-to",
        target_ext.lstrip("."),
        "--outdir",
        str(output_dir),
        str(input_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        return None
    expected = output_dir / f"{input_path.stem}.{target_ext.lstrip('.')}"
    return expected if expected.exists() and expected.stat().st_size > 0 else None


def find_unicode_font() -> Optional[Path]:
    """Locate a TTF font supporting Cyrillic & Latin extended (Uzbek/Russian/English)."""
    candidates = [
        # Windows system fonts
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path(r"C:\Windows\Fonts\calibri.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\times.ttf"),
        # Linux / Docker fonts (DejaVu / Liberation)
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/freefont/FreeSans.ttf"),
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def strip_markdown_bold(text: str) -> str:
    """Clean simple markdown markers for plain document rendering."""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text)
