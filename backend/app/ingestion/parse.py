"""Parse an uploaded file into cleaned text split into citable sections.

A section is one PDF page or one DOCX heading section (TXT has one). Sections are cleaned,
then joined with a blank line into the cleaned full-document text; ``Section.start/end``
and every chunk offset index into that text (see chunks.char_start in 001_init.sql).
"""

import io
import re
from dataclasses import dataclass

import docx
import pymupdf
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.errors import InvalidDocumentError, UnsupportedFileTypeError
from app.ingestion.layout import page_spans, page_text
from app.ingestion.pdf import PYMUPDF_LOCK
from app.ingestion.validate import DOCX_LOCK, MIME_TYPES, decode_text

MAX_TEXT_CHARS = 10_000_000
MAX_LABEL_CHARS = 200
SECTION_SEPARATOR = "\n\n"

TOO_LONG = (
    "This document is too long to index. Split it into smaller files and upload them separately."
)
NO_TEXT = "No extractable text was found. Scanned or image-only files are not supported."
UNREADABLE = "The file could not be read."

_LINE_BREAKS = re.compile(r"\r\n|[\r\f\v]")
# NUL and other C0/DEL controls (Postgres rejects NUL); \t and \n are kept.
_CONTROLS = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_LONE_SURROGATES = re.compile("[\ud800-\udfff]")
_TRAILING_SPACES = re.compile(r"[ \t]+\n")
_EXTRA_BLANK_LINES = re.compile(r"\n{3,}")
# Latin ligatures U+FB00..U+FB06 only. Not NFKC: it would also turn "10²" into "102".
_LIGATURES = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\ufb05": "st",
        "\ufb06": "st",
    }
)


@dataclass(frozen=True)
class Section:
    start: int  # inclusive offset into ParsedDocument.text
    end: int  # exclusive
    page_number: int | None  # 1-based, PDFs only
    heading: str | None  # DOCX heading, None elsewhere


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    sections: tuple[Section, ...]
    title: str | None
    page_count: int | None


def clean_text(text: str) -> str:
    text = text.translate(_LIGATURES)
    text = _LINE_BREAKS.sub("\n", text)  # \f and \v too, so words on either side stay apart
    text = _CONTROLS.sub("", text)
    text = _LONE_SURROGATES.sub("", text)
    text = _TRAILING_SPACES.sub("\n", text)
    return _EXTRA_BLANK_LINES.sub("\n\n", text).strip()


def parse_document(data: bytes, mime_type: str) -> ParsedDocument:
    """Raises InvalidDocumentError with a user-facing message; the cause is chained for logs."""
    try:
        if mime_type == MIME_TYPES["pdf"]:
            return _parse_pdf(data)
        if mime_type == MIME_TYPES["docx"]:
            return _parse_docx(data)
        if mime_type == MIME_TYPES["txt"]:
            return _parse_txt(data)
    except InvalidDocumentError:
        raise
    except UnsupportedFileTypeError as exc:
        raise InvalidDocumentError(str(exc)) from exc
    except Exception as exc:  # any parser failure on untrusted input means unreadable
        raise InvalidDocumentError(UNREADABLE) from exc
    raise InvalidDocumentError(UNREADABLE)


class _CharBudget:
    """Counts raw extracted characters so extraction stops as soon as the cap is passed."""

    def __init__(self) -> None:
        self.used = 0

    def take(self, text: str) -> str:
        self.used += len(text)
        if self.used > MAX_TEXT_CHARS:
            raise InvalidDocumentError(TOO_LONG)
        return text


def _parse_pdf(data: bytes) -> ParsedDocument:
    budget = _CharBudget()
    with PYMUPDF_LOCK:
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            # Reading order from span positions (see app.ingestion.layout), page by page so the
            # budget stops a huge file early.
            pages = [budget.take(page_text(page_spans(page))) for page in doc]
            title = (doc.metadata or {}).get("title")
        finally:
            doc.close()
    blocks = [(text, number, None) for number, text in enumerate(pages, start=1)]
    return _assemble(blocks, title=title, page_count=len(pages))


@dataclass
class _DocxSection:
    heading: str | None
    parts: list[str]
    has_body: bool = False


def _parse_docx(data: bytes) -> ParsedDocument:
    budget = _CharBudget()
    sections: list[_DocxSection] = []
    with DOCX_LOCK:
        document = docx.Document(io.BytesIO(data))
        title = document.core_properties.title
        # paragraph.style costs ~0.3 ms per call: resolve style ids to names once per document.
        style_names = {style.style_id: style.name for style in document.styles}
        for item in document.iter_inner_content():
            if isinstance(item, Paragraph):
                text = budget.take(item.text)
                if not text.strip():
                    continue
                if _is_heading(style_names.get(item._p.style)):  # pStyle id; None = default
                    last = sections[-1] if sections else None
                    if last is not None and last.heading is not None and not last.has_body:
                        # Heading right after a heading: fold into one section, not a lone chunk.
                        last.heading = text
                        last.parts.append(text)
                    else:
                        sections.append(_DocxSection(text, [text]))
                    continue
            elif isinstance(item, Table):
                text = _table_text(item, budget)
                if not text.strip():
                    continue
            else:
                continue
            if not sections:
                sections.append(_DocxSection(None, []))
            sections[-1].parts.append(text)
            sections[-1].has_body = True
    blocks = [("\n".join(s.parts), None, s.heading) for s in sections]
    return _assemble(blocks, title=title, page_count=None)


def _is_heading(style_name: str | None) -> bool:
    return bool(style_name) and (style_name.startswith("Heading") or style_name == "Title")


def _table_text(table: Table, budget: _CharBudget) -> str:
    # Never row.cells: it repeats a merged cell gridSpan times (a tiny file can claim millions).
    # Each real <w:tc> and each <w:p> inside it (nested tables included) is read exactly once.
    rows = []
    for tr in table._tbl.tr_lst:
        cells = []
        for tc in tr.tc_lst:
            cells.append(" ".join(budget.take(p.text) for p in tc.iter(qn("w:p"))))
        rows.append(" | ".join(cells))
    return "\n".join(rows)


def _parse_txt(data: bytes) -> ParsedDocument:
    text = _CharBudget().take(decode_text(data))
    return _assemble([(text, None, None)], title=None, page_count=None)


def _assemble(
    blocks: list[tuple[str, int | None, str | None]], *, title: str | None, page_count: int | None
) -> ParsedDocument:
    pieces: list[str] = []
    sections: list[Section] = []
    offset = 0
    for raw, page_number, heading in blocks:
        text = clean_text(raw)
        if not text:
            continue
        if pieces:
            pieces.append(SECTION_SEPARATOR)
            offset += len(SECTION_SEPARATOR)
        pieces.append(text)
        sections.append(Section(offset, offset + len(text), page_number, _label(heading)))
        offset += len(text)
    if not sections:
        raise InvalidDocumentError(NO_TEXT)
    return ParsedDocument("".join(pieces), tuple(sections), _label(title), page_count)


def _label(text: str | None) -> str | None:
    """One-line, cleaned, capped heading or title; None if blank."""
    if not text:
        return None
    label = " ".join(clean_text(text).split())[:MAX_LABEL_CHARS]
    return label or None
