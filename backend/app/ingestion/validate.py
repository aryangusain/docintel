"""Upload validation: pure functions, type detected from content only.

The client's Content-Type and extension are never trusted for the type; the extension
only has to agree with what the content turned out to be.
"""

import codecs
import hashlib
import io
import re
import threading
import unicodedata
import zipfile
from dataclasses import dataclass

import charset_normalizer
import docx

from app.core.config import Settings
from app.core.errors import FileTooLargeError, InvalidDocumentError, UnsupportedFileTypeError
from app.ingestion.pdf import inspect_pdf

MIB = 1024 * 1024
MAX_FILENAME_LENGTH = 255
MAX_DOCX_ENTRIES = 1000
# One cap over ALL entries: python-docx finds parts by relationship and content type,
# not by file extension, so a cap on .xml/.rels names alone could be bypassed.
MAX_DOCX_UNCOMPRESSED_BYTES = 20 * MIB

MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
}

# python-docx/lxml parsing is CPU and memory heavy: parse one DOCX at a time.
DOCX_LOCK = threading.Lock()

_ZIP_MAGIC = b"PK\x03\x04"
_PDF_MAGIC = b"%PDF-"
_ZIP_ENCRYPTED_FLAG = 0x1
_DOCX_REQUIRED_PARTS = frozenset({"[Content_Types].xml", "word/document.xml"})
# NUL and C0 controls except \t \n \f \r.
_FORBIDDEN_TEXT_BYTES = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f]")
_STRIPPED_CATEGORIES = frozenset({"Cc", "Cf", "Cs"})  # controls, bidi/format, lone surrogates

_UNSUPPORTED = "Only PDF, DOCX and TXT files are supported."
_UTF16 = "UTF-16 text is not supported; save the file as UTF-8."


@dataclass(frozen=True)
class ValidatedFile:
    filename: str  # sanitized display name; never used in the storage path
    extension: str  # detected type: "pdf" | "docx" | "txt"
    mime_type: str
    size_bytes: int
    page_count: int | None
    content_hash: str


def sha256_hex(data: bytes) -> str:
    """Lowercase hex SHA-256, matching the documents.content_hash CHECK."""
    return hashlib.sha256(data).hexdigest()


def sanitize_filename(raw: str) -> str:
    """Basename only, no control/format characters, at most 255 chars (extension kept)."""
    name = re.split(r"[/\\]", raw)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) not in _STRIPPED_CATEGORIES)
    name = name.strip()
    if len(name) > MAX_FILENAME_LENGTH:
        stem, dot, ext = name.rpartition(".")
        if dot and stem and len(ext) < MAX_FILENAME_LENGTH - 1:
            name = f"{stem[: MAX_FILENAME_LENGTH - len(ext) - 1]}.{ext}"
        else:
            name = name[:MAX_FILENAME_LENGTH]
    return name


def validate_upload(data: bytes, raw_filename: str, settings: Settings) -> ValidatedFile:
    if not data:
        raise InvalidDocumentError("The file is empty.")
    if len(data) > settings.max_file_size_mb * MIB:
        raise FileTooLargeError(f"The file exceeds the {settings.max_file_size_mb} MB limit.")

    filename = sanitize_filename(raw_filename)
    _, dot, ext = filename.rpartition(".")
    ext = ext.lower() if dot else ""
    if ext not in MIME_TYPES:
        raise UnsupportedFileTypeError(_UNSUPPORTED)

    detected = _detect_type(data)
    if detected != ext:
        raise UnsupportedFileTypeError(f"The file content does not match its .{ext} extension.")

    page_count: int | None = None
    if detected == "pdf":
        page_count = _check_pdf(data, settings.max_pdf_pages)
    elif detected == "docx":
        _check_docx(data)

    return ValidatedFile(
        filename=filename,
        extension=detected,
        mime_type=MIME_TYPES[detected],
        size_bytes=len(data),
        page_count=page_count,
        content_hash=sha256_hex(data),
    )


def _detect_type(data: bytes) -> str:
    if data.startswith(_PDF_MAGIC):
        return "pdf"
    if data.startswith(_ZIP_MAGIC):
        return "docx"  # confirmed (or rejected) by _check_docx
    decode_text(data)
    return "txt"


def decode_text(data: bytes) -> str:
    """Decode a TXT upload. Validation and parsing share this so they always agree."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raise UnsupportedFileTypeError(_UTF16)
    if _FORBIDDEN_TEXT_BYTES.search(data):
        if _looks_like_utf16(data):
            raise UnsupportedFileTypeError(_UTF16)
        raise UnsupportedFileTypeError(_UNSUPPORTED)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    best = charset_normalizer.from_bytes(data).best()
    if best is None:
        raise UnsupportedFileTypeError("The text encoding is not recognized; save it as UTF-8.")
    return str(best)


def _looks_like_utf16(data: bytes) -> bool:
    # ASCII-range UTF-16 has a NUL in every other byte.
    quarter = len(data) // 4
    return data[0::2].count(0) > quarter or data[1::2].count(0) > quarter


def _check_pdf(data: bytes, max_pages: int) -> int:
    try:
        page_count, encrypted = inspect_pdf(data)
    except Exception as exc:  # any pymupdf failure on untrusted input means a corrupt file
        raise InvalidDocumentError("The PDF is corrupt or cannot be opened.") from exc
    if encrypted:
        raise InvalidDocumentError("Password-protected or encrypted PDFs are not supported.")
    if page_count < 1:
        raise InvalidDocumentError("The PDF is corrupt or has no pages.")
    if page_count > max_pages:
        raise InvalidDocumentError(f"The PDF has {page_count} pages; the maximum is {max_pages}.")
    return page_count


def _check_docx(data: bytes) -> None:
    corrupt = "The DOCX file is corrupt or cannot be opened."
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except Exception as exc:  # any zipfile failure on untrusted input means a corrupt file
        raise InvalidDocumentError(corrupt) from exc

    # Zip-bomb guard on declared sizes, before anything decompresses. zipfile never
    # inflates an entry past its declared size (and fails the CRC), so these bound the work.
    if len(entries) > MAX_DOCX_ENTRIES:
        raise InvalidDocumentError("The DOCX file has too many internal parts.")
    if sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
        raise InvalidDocumentError("The DOCX file is too large when uncompressed.")
    if any(entry.flag_bits & _ZIP_ENCRYPTED_FLAG for entry in entries):
        raise InvalidDocumentError("Encrypted DOCX files are not supported.")
    if not _DOCX_REQUIRED_PARTS <= {entry.filename for entry in entries}:
        raise InvalidDocumentError("The file is not a valid DOCX document.")

    try:
        with DOCX_LOCK:
            docx.Document(io.BytesIO(data))
    except Exception as exc:  # any parser failure (incl. .docm content type) means invalid
        raise InvalidDocumentError(corrupt) from exc
