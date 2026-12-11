"""Security utilities: file validation, MIME checks, filename sanitization, and safe storage."""

from __future__ import annotations

import hashlib
import hmac
import html
import mimetypes
import os
import re
import secrets
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Iterable, Optional, Set

from app.core.config import get_settings
from app.core.exceptions import SecurityError, ValidationError
from app.core.logging import redact_secrets

# Zip-bomb / archive safety limits
MAX_ZIP_FILES = 2000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_ZIP_COMPRESSION_RATIO = 100.0

# Allowed extensions and their expected MIME types
ALLOWED_MIME_BY_EXTENSION: dict[str, Set[str]] = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
        "application/octet-stream",
    },
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
        "application/octet-stream",
    },
    ".txt": {"text/plain", "application/octet-stream"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".png": {"image/png"},
    ".webp": {"image/webp"},
    ".bmp": {"image/bmp", "image/x-ms-bmp"},
    ".tiff": {"image/tiff"},
    ".tif": {"image/tiff"},
    ".zip": {"application/zip", "application/x-zip-compressed", "application/octet-stream"},
}

# Magic byte signatures for strict binary verification
MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    ".pdf": (b"%PDF-",),
    ".docx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".xlsx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".webp": (b"RIFF",),
    ".bmp": (b"BM",),
    ".tiff": (b"II*\x00", b"MM\x00*"),
    ".tif": (b"II*\x00", b"MM\x00*"),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
}

FORBIDDEN_EXTENSIONS: Set[str] = {
    ".exe", ".bat", ".cmd", ".sh", ".ps1", ".vbs", ".js", ".msi", ".dll",
    ".com", ".scr", ".pif", ".jar", ".py", ".rb", ".php", ".pl", ".html", ".htm", ".svg",
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u0400-\u04FF\u0100-\u017F]+")


def sanitize_filename(filename: str, max_length: int = 120) -> str:
    """Strip path traversal, control chars, and unsafe characters from filenames."""
    if not filename:
        return f"file_{uuid.uuid4().hex[:8]}"
    # Take basename only to prevent directory traversal
    name = os.path.basename(filename.replace("\\", "/"))
    name = name.replace("\x00", "").strip(". ")
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    if ext in FORBIDDEN_EXTENSIONS:
        raise SecurityError(f"Forbidden file extension: {ext}")
    stem = _SAFE_FILENAME_RE.sub("_", stem).strip("._") or f"doc_{uuid.uuid4().hex[:8]}"
    stem = stem[: max(1, max_length - len(ext))]
    return f"{stem}{ext}"


def detect_mime_type(file_path: Path) -> str:
    """Detect MIME type using python-magic if available, falling back to magic bytes & mimetypes."""
    try:
        import magic  # type: ignore

        mime = magic.from_file(str(file_path), mime=True)
        if mime:
            return mime
    except Exception:
        pass

    # Fallback: check magic header bytes
    try:
        header = file_path.read_bytes()[:16]
        if header.startswith(b"%PDF-"):
            return "application/pdf"
        if header.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if header.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if header.startswith(b"BM"):
            return "image/bmp"
        if header.startswith(b"RIFF") and b"WEBP" in header:
            return "image/webp"
        if header.startswith(b"PK\x03\x04"):
            ext = file_path.suffix.lower()
            if ext == ".docx":
                return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            if ext == ".xlsx":
                return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            return "application/zip"
    except OSError:
        pass

    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def validate_file(
    file_path: Path,
    allowed_extensions: Optional[Iterable[str]] = None,
    max_size_mb: Optional[int] = None,
) -> tuple[str, int]:
    """
    Validate an uploaded or generated file for existence, size, extension,
    magic bytes, and MIME type.

    Returns (detected_mime_type, size_bytes).
    """
    if not file_path.exists() or not file_path.is_file():
        raise ValidationError("File does not exist.")

    ext = file_path.suffix.lower()
    if ext in FORBIDDEN_EXTENSIONS:
        raise SecurityError(f"Executable or unsafe file type '{ext}' is not allowed.")

    allowed = (
        {e.lower() if e.startswith(".") else f".{e.lower()}" for e in allowed_extensions}
        if allowed_extensions is not None
        else set(ALLOWED_MIME_BY_EXTENSION.keys())
    )
    if ext not in allowed:
        raise ValidationError(f"Unsupported file extension '{ext}'. Allowed: {', '.join(sorted(allowed))}")

    size_bytes = file_path.stat().st_size
    if size_bytes == 0:
        raise ValidationError("File is empty (0 bytes).")

    limit_mb = max_size_mb or get_settings().default_max_file_size_mb
    if size_bytes > limit_mb * 1024 * 1024:
        raise ValidationError(f"File exceeds maximum allowed size of {limit_mb} MB.")

    # Verify magic bytes for binary formats
    if ext in MAGIC_SIGNATURES:
        with file_path.open("rb") as f:
            head = f.read(16)
        if not any(head.startswith(sig) for sig in MAGIC_SIGNATURES[ext]):
            raise ValidationError(f"File content does not match expected '{ext}' format.")

    mime = detect_mime_type(file_path)
    allowed_mimes = ALLOWED_MIME_BY_EXTENSION.get(ext)
    if allowed_mimes and mime not in allowed_mimes:
        # Allow text/plain for .txt even with charset variations
        if not (ext == ".txt" and mime.startswith("text/")):
            raise ValidationError(f"Detected MIME type '{mime}' does not match extension '{ext}'.")

    # Guard against ZIP/DOCX/XLSX decompression bombs and zip-slip entries
    if ext in {".zip", ".docx", ".xlsx"}:
        validate_zip_archive(file_path)

    return mime, size_bytes


def validate_zip_archive(file_path: Path) -> None:
    """Inspect ZIP-based archives (.zip, .docx, .xlsx) for decompression bombs and zip-slip."""
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_FILES:
                raise SecurityError("Archive contains too many files.")
            total_uncompressed = 0
            total_compressed = 0
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in Path(name).parts:
                    raise SecurityError("Archive contains unsafe path traversal entries.")
                total_uncompressed += info.file_size
                total_compressed += max(0, info.compress_size)
                if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise SecurityError("Archive uncompressed size exceeds safety limit.")
            if total_uncompressed > 1024 * 1024 and total_compressed > 0:
                ratio = total_uncompressed / total_compressed
                if ratio > MAX_ZIP_COMPRESSION_RATIO:
                    raise SecurityError("Archive compression ratio exceeds safety limit (possible zip bomb).")
    except zipfile.BadZipFile as exc:
        raise ValidationError("Corrupted or invalid archive file.") from exc


def safe_user_error(exc: Exception, max_length: int = 240) -> str:
    """Return an HTML-escaped, secret-redacted, non-leaking error summary for end users."""
    raw = redact_secrets(str(exc) or exc.__class__.__name__)
    # Strip Windows/POSIX filesystem paths that could leak host layout
    raw = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "[path]", raw)
    raw = re.sub(r"/(?:app|home|root|tmp|var|etc|usr)/[^\s'\"]+", "[path]", raw)
    if len(raw) > max_length:
        raw = raw[:max_length].rstrip() + "..."
    return html.escape(raw)


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_user_storage_dir(user_id: str) -> Path:
    """Return an isolated storage directory for a specific user."""
    safe_uid = re.sub(r"[^A-Za-z0-9_-]", "", str(user_id))
    user_dir = get_settings().uploads_path / safe_uid
    user_dir.mkdir(parents=True, exist_ok=True)
    return user_dir


def create_temp_workdir(prefix: str = "job_") -> Path:
    """Create an isolated temporary directory inside configured temp_path."""
    workdir = get_settings().temp_path / f"{prefix}{uuid.uuid4().hex}"
    workdir.mkdir(parents=True, exist_ok=True)
    return workdir


def ensure_within_storage(path: Path) -> Path:
    """Guard against path traversal outside storage_path."""
    resolved = path.resolve()
    storage_root = get_settings().storage_path.resolve()
    try:
        resolved.relative_to(storage_root)
    except ValueError as exc:
        raise SecurityError("Access outside storage directory is forbidden.") from exc
    return resolved


def cleanup_expired_temp_files(ttl_minutes: Optional[int] = None) -> int:
    """Delete temporary files and folders older than ttl_minutes."""
    settings = get_settings()
    ttl = ttl_minutes if ttl_minutes is not None else settings.temp_file_ttl_minutes
    cutoff = time.time() - (ttl * 60)
    removed = 0
    temp_root = settings.temp_path
    if not temp_root.exists():
        return 0

    for entry in temp_root.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def verify_admin_api_key(provided_key: str) -> bool:
    """Constant-time comparison for Admin API key."""
    expected = get_settings().admin_api_key
    if not provided_key or not expected:
        return False
    return hmac.compare_digest(provided_key.encode("utf-8"), expected.encode("utf-8"))


def generate_secure_token(nbytes: int = 32) -> str:
    """Generate a cryptographically secure random URL-safe token."""
    return secrets.token_urlsafe(nbytes)
