import hashlib
import io
import zipfile
from types import TracebackType

import docx
import pymupdf
import pytest

import app.ingestion.pdf as pdf_module
import app.ingestion.validate as validate_module
from app.core.config import Settings
from app.core.errors import FileTooLargeError, InvalidDocumentError, UnsupportedFileTypeError
from app.ingestion.validate import (
    MAX_DOCX_ENTRIES,
    MAX_DOCX_UNCOMPRESSED_BYTES,
    MIB,
    sanitize_filename,
    sha256_hex,
    validate_upload,
)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, gemini_model="test-model")  # type: ignore[call-arg]


def make_pdf(pages: int = 1, encrypt: bool = False) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Page {i + 1}")
    options = (
        {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": "user", "owner_pw": "owner"}
        if encrypt
        else {}
    )
    data = doc.tobytes(**options)
    doc.close()
    return data


def make_docx() -> bytes:
    document = docx.Document()
    document.add_paragraph("Hello from a generated DOCX.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_zip(entries: dict[str, bytes], encrypted: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    data = bytearray(buffer.getvalue())
    if encrypted:
        # zipfile cannot write encrypted entries: set bit 0 of the general-purpose flags
        # (offset 8) in every central-directory header, which is what infolist() reads.
        start = 0
        while (start := data.find(b"PK\x01\x02", start)) != -1:
            data[start + 8] |= 0x1
            start += 4
    return bytes(data)


DOCX_SKELETON = {
    "[Content_Types].xml": b"<Types/>",
    "word/document.xml": b"<w:document/>",
}


# --- happy paths --------------------------------------------------------------


def test_valid_pdf(settings: Settings) -> None:
    data = make_pdf(pages=3)
    result = validate_upload(data, "report.PDF", settings)
    assert result.extension == "pdf"
    assert result.mime_type == "application/pdf"
    assert result.page_count == 3
    assert result.size_bytes == len(data)
    assert result.filename == "report.PDF"


def test_pdf_at_page_limit(settings: Settings) -> None:
    assert validate_upload(make_pdf(pages=50), "a.pdf", settings).page_count == 50


def test_valid_docx(settings: Settings) -> None:
    result = validate_upload(make_docx(), "notes.docx", settings)
    assert result.extension == "docx"
    assert result.mime_type == DOCX_MIME
    assert result.page_count is None


def test_valid_utf8_txt_with_bom_and_allowed_controls(settings: Settings) -> None:
    data = "﻿café\tline\r\nnext\x0cpage\n".encode()
    result = validate_upload(data, "a.txt", settings)
    assert result.extension == "txt"
    assert result.mime_type == "text/plain"
    assert result.page_count is None


def test_latin1_txt_accepted_via_charset_normalizer(settings: Settings) -> None:
    text = "Le café était très chaud, et la crème brûlée était délicieuse. " * 20
    assert validate_upload(text.encode("latin-1"), "a.txt", settings).extension == "txt"


def test_hash_is_lowercase_sha256(settings: Settings) -> None:
    data = b"hello world\n"
    expected = hashlib.sha256(data).hexdigest()
    assert sha256_hex(data) == expected
    assert validate_upload(data, "a.txt", settings).content_hash == expected
    assert expected == expected.lower() and len(expected) == 64


# --- type detection -----------------------------------------------------------


def test_exe_renamed_pdf_rejected(settings: Settings) -> None:
    exe = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 100
    with pytest.raises(UnsupportedFileTypeError):
        validate_upload(exe, "invoice.pdf", settings)


def test_docx_named_pdf_rejected(settings: Settings) -> None:
    with pytest.raises(UnsupportedFileTypeError, match="does not match"):
        validate_upload(make_docx(), "x.pdf", settings)


def test_pdf_named_txt_rejected(settings: Settings) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        validate_upload(make_pdf(), "x.txt", settings)


def test_binary_txt_rejected(settings: Settings) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        validate_upload(bytes(range(256)) * 4, "data.txt", settings)


def test_c0_control_byte_rejected(settings: Settings) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        validate_upload(b"hello\x1bworld", "a.txt", settings)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param("hello world, plain text".encode("utf-16"), id="with-bom"),
        pytest.param("hello world, plain text".encode("utf-16-le"), id="no-bom"),
    ],
)
def test_utf16_rejected_with_utf8_hint(settings: Settings, data: bytes) -> None:
    with pytest.raises(UnsupportedFileTypeError, match="save the file as UTF-8"):
        validate_upload(data, "a.txt", settings)


@pytest.mark.parametrize("name", ["a.exe", "a.zip", "noextension", "a.doc", ""])
def test_disallowed_extension_rejected(settings: Settings, name: str) -> None:
    with pytest.raises(UnsupportedFileTypeError):
        validate_upload(b"plain text", name, settings)


# --- size and emptiness -------------------------------------------------------


def test_empty_file_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError, match="empty"):
        validate_upload(b"", "a.txt", settings)


def test_oversize_rejected(settings: Settings) -> None:
    with pytest.raises(FileTooLargeError):
        validate_upload(b"a" * (5 * MIB + 1), "a.txt", settings)


# --- PDF ----------------------------------------------------------------------


def test_pdf_over_page_limit_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError, match="51 pages"):
        validate_upload(make_pdf(pages=51), "big.pdf", settings)


def test_encrypted_pdf_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError, match="encrypted"):
        validate_upload(make_pdf(encrypt=True), "secret.pdf", settings)


def test_corrupt_pdf_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError):
        validate_upload(b"%PDF-1.7\n" + b"\xde\xad\xbe\xef" * 64, "bad.pdf", settings)


class SpyLock:
    def __init__(self) -> None:
        self.entered = 0
        self.held = False

    def __enter__(self) -> None:
        self.entered += 1
        self.held = True

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.held = False


def test_pdf_checks_hold_the_shared_pymupdf_lock(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = make_pdf()  # built before the spy is installed
    lock = SpyLock()
    real_open = pymupdf.open

    def checked_open(*args: object, **kwargs: object) -> pymupdf.Document:
        assert lock.held, "pymupdf.open called without PYMUPDF_LOCK"
        assert kwargs.get("filetype") == "pdf"
        return real_open(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(pdf_module, "PYMUPDF_LOCK", lock)
    monkeypatch.setattr(pdf_module.pymupdf, "open", checked_open)
    validate_upload(data, "a.pdf", settings)
    assert lock.entered == 1


# --- DOCX ---------------------------------------------------------------------


def test_docx_parse_holds_the_docx_lock(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = make_docx()  # built before the spy is installed
    lock = SpyLock()
    real_document = docx.Document

    def checked_document(*args: object, **kwargs: object) -> object:
        assert lock.held, "docx.Document called without DOCX_LOCK"
        return real_document(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(validate_module, "DOCX_LOCK", lock)
    monkeypatch.setattr(validate_module.docx, "Document", checked_document)
    validate_upload(data, "a.docx", settings)
    assert lock.entered == 1


def test_docx_too_many_entries_rejected(settings: Settings) -> None:
    entries = dict(DOCX_SKELETON)
    entries.update({f"word/media/{i}.bin": b"x" for i in range(MAX_DOCX_ENTRIES)})
    with pytest.raises(InvalidDocumentError, match="too many"):
        validate_upload(make_zip(entries), "bomb.docx", settings)


def test_docx_zip_bomb_in_non_xml_named_part_rejected(settings: Settings) -> None:
    # python-docx resolves parts by relationship, so the name must not matter.
    huge_xml = b"<w:document>" + b" " * MAX_DOCX_UNCOMPRESSED_BYTES + b"</w:document>"
    data = make_zip({**DOCX_SKELETON, "word/document.bin": huge_xml})
    assert len(data) < 5 * MIB  # compressed it passes the upload size limit
    with pytest.raises(InvalidDocumentError, match="uncompressed"):
        validate_upload(data, "bomb.docx", settings)


def test_docx_encrypted_entry_rejected(settings: Settings) -> None:
    data = make_zip(DOCX_SKELETON, encrypted=True)
    with pytest.raises(InvalidDocumentError, match="Encrypted"):
        validate_upload(data, "locked.docx", settings)


def test_zip_without_document_part_rejected(settings: Settings) -> None:
    data = make_zip({"[Content_Types].xml": b"<Types/>", "other.txt": b"x"})
    with pytest.raises(InvalidDocumentError, match="not a valid DOCX"):
        validate_upload(data, "fake.docx", settings)


def test_docx_parser_failure_rejected(settings: Settings) -> None:
    # Required parts present, but python-docx cannot load them.
    with pytest.raises(InvalidDocumentError, match="corrupt"):
        validate_upload(make_zip(DOCX_SKELETON), "broken.docx", settings)


def test_truncated_zip_rejected(settings: Settings) -> None:
    with pytest.raises(InvalidDocumentError, match="corrupt"):
        validate_upload(make_docx()[:200], "cut.docx", settings)


# --- filenames ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../x.pdf", "x.pdf"),
        ("..\\..\\windows\\x.pdf", "x.pdf"),
        ("/etc/passwd/../report.txt", "report.txt"),
        ("  spaced name.txt  ", "spaced name.txt"),
        ("bad\x00\x07name\n.txt", "badname.txt"),
        ("invoice‮fdp.txt", "invoicefdp.txt"),  # bidi override stripped
        ("..", ".."),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_caps_length_and_keeps_extension() -> None:
    name = sanitize_filename("a" * 300 + ".docx")
    assert len(name) == 255
    assert name.endswith(".docx")


def test_traversal_filename_validates_to_basename(settings: Settings) -> None:
    assert validate_upload(make_pdf(), "../../x.pdf", settings).filename == "x.pdf"
