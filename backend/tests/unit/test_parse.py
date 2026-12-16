import io
from collections.abc import Callable

import docx
import pymupdf
import pytest
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

import app.ingestion.parse as parse_module
from app.core.errors import InvalidDocumentError
from app.ingestion.parse import NO_TEXT, TOO_LONG, UNREADABLE, clean_text, parse_document
from app.ingestion.validate import MIME_TYPES, decode_text

PDF, DOCX, TXT = MIME_TYPES["pdf"], MIME_TYPES["docx"], MIME_TYPES["txt"]


def make_pdf(pages: list[str], title: str | None = None) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text)
    if title:
        doc.set_metadata({"title": title})
    data = doc.tobytes()
    doc.close()
    return data


def docx_bytes(document: docx.document.Document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def section_texts(parsed: parse_module.ParsedDocument) -> list[str]:
    return [parsed.text[s.start : s.end] for s in parsed.sections]


def test_clean_text_removes_what_postgres_rejects_and_keeps_words_apart() -> None:
    raw = "a\x00b\ud800c\r\nd\re\ff\vg  \n\n\n\nh\x07"
    assert clean_text(raw) == "abc\nd\ne\nf\ng\n\nh"


def test_pdf_one_section_per_page_with_1_based_numbers() -> None:
    parsed = parse_document(make_pdf(["First page", "", "Third page"], title="My Title"), PDF)
    assert [s.page_number for s in parsed.sections] == [1, 3]  # blank page skipped
    assert section_texts(parsed) == ["First page", "Third page"]
    assert parsed.text == "First page\n\nThird page"
    assert parsed.title == "My Title"
    assert parsed.page_count == 3
    assert all(s.heading is None for s in parsed.sections)


PROSE = (
    "Recovery plans describe how a workload returns to service after a disaster, which people "
    "act, which systems are restored first and how the team confirms that data is complete. "
)


def pdf_bytes(draw: Callable[[pymupdf.Page], None]) -> bytes:
    doc = pymupdf.open()
    draw(doc.new_page())
    data = doc.tobytes()
    doc.close()
    return data


def two_columns(page: pymupdf.Page, top: float = 80, bottom: float = 700) -> None:
    page.insert_textbox(pymupdf.Rect(50, top, 280, bottom), "LEFTSTART " + PROSE * 3 + "LEFTEND")
    page.insert_textbox(pymupdf.Rect(320, top, 550, bottom), "RIGHTSTART " + PROSE * 3 + "RIGHTEND")


def test_pdf_bold_words_drawn_later_stay_in_reading_order() -> None:
    def draw(page: pymupdf.Page) -> None:
        head, word = "a cache", " MUST NOT "
        x_word = 50 + pymupdf.get_text_length(head, fontsize=11)
        x_tail = x_word + pymupdf.get_text_length(word, fontname="hebo", fontsize=11)
        page.insert_text((50, 100), head, fontsize=11)
        page.insert_text((x_tail, 100), "reuse that response.", fontsize=11)
        page.insert_text((50, 130), "Next line.", fontsize=11)
        page.insert_text((x_word, 100), word, fontname="hebo", fontsize=11)  # drawn last

    assert parse_document(pdf_bytes(draw), PDF).text == (
        "a cache MUST NOT reuse that response.\nNext line."
    )


def test_pdf_two_columns_are_read_left_then_right() -> None:
    text = parse_document(pdf_bytes(two_columns), PDF).text
    assert text.startswith("LEFTSTART") and text.endswith("RIGHTEND")
    assert text.index("LEFTEND") < text.index("RIGHTSTART")


def test_pdf_two_columns_keep_full_width_title_and_footer_in_place() -> None:
    def draw(page: pymupdf.Page) -> None:
        page.insert_text((50, 60), "Disaster recovery options in the cloud: a full width title")
        two_columns(page, top=80, bottom=700)
        page.insert_text((50, 760), "Footer note that spans the whole width of the page body")

    text = parse_document(pdf_bytes(draw), PDF).text
    assert text.startswith("Disaster recovery options")
    assert text.index("LEFTEND") < text.index("RIGHTSTART")
    assert text.endswith("whole width of the page body")


def test_pdf_three_column_table_rows_stay_together() -> None:
    rows = [("Part", "Model", "Lead time")] + [
        (f"AV-DC-04{i}-B", f"Atlas A4{i}", f"{10 + i} days") for i in range(8)
    ]

    def draw(page: pymupdf.Page) -> None:
        for r, cells in enumerate(rows):
            for x, cell in zip((50, 250, 450), cells, strict=True):
                page.insert_text((x, 100 + 20 * r), cell)

    lines = parse_document(pdf_bytes(draw), PDF).text.split("\n")
    assert lines == [" ".join(cells) for cells in rows]


def test_pdf_columns_above_a_table_are_read_by_column_and_the_table_by_row() -> None:
    def draw(page: pymupdf.Page) -> None:
        page.insert_text((50, 60), "Quarterly factory performance across all sites this year")
        two_columns(page, top=80, bottom=300)
        page.insert_text((50, 360), "Quarterly scorecard")
        for r, cells in enumerate([("Product", "Planned", "Actual"), ("Atlas A20", "720", "746")]):
            for x, cell in zip((50, 250, 450), cells, strict=True):
                page.insert_text((x, 400 + 20 * r), cell)

    text = parse_document(pdf_bytes(draw), PDF).text
    assert text.index("LEFTEND") < text.index("RIGHTSTART") < text.index("Quarterly scorecard")
    assert text.endswith("Quarterly scorecard\nProduct Planned Actual\nAtlas A20 720 746")


BODY = [f"Line {w} of the body text sits here" for w in ("one", "two", "three", "four", "five")]


def body(page: pymupdf.Page, x: float = 60, top: float = 100) -> None:
    for i, line in enumerate(BODY):
        page.insert_text((x, top + 16 * i), line, fontsize=11)


def lines_of(draw: Callable[[pymupdf.Page], None]) -> list[str]:
    return parse_document(pdf_bytes(draw), PDF).text.split("\n")


def test_pdf_vertical_margin_text_follows_one_column_text() -> None:
    def draw(page: pymupdf.Page) -> None:
        body(page)
        page.insert_text((25, 300), "RECEIVED 12 DEC", fontsize=9, rotate=90)

    assert lines_of(draw) == [*BODY, "RECEIVED 12 DEC"]


def test_pdf_vertical_margin_text_follows_two_columns() -> None:
    def draw(page: pymupdf.Page) -> None:
        two_columns(page)
        page.insert_text((25, 500), "RECEIVED 12 DEC", fontsize=9, rotate=90)

    lines = lines_of(draw)
    assert lines[0].startswith("LEFTSTART") and lines[-1] == "RECEIVED 12 DEC"
    text = "\n".join(lines)
    assert text.index("LEFTEND") < text.index("RIGHTSTART") < text.index("RIGHTEND")


def test_pdf_large_first_letter_does_not_merge_the_lines_it_overlaps() -> None:
    def draw(page: pymupdf.Page) -> None:
        page.insert_text((60, 132), "W", fontsize=44)  # about three body lines high
        body(page, x=100)

    lines = lines_of(draw)
    assert "W" in lines
    assert [line for line in lines if line != "W"] == BODY


def test_pdf_diagonal_watermark_follows_the_page_text() -> None:
    def draw(page: pymupdf.Page) -> None:
        body(page)
        at = pymupdf.Point(150, 400)
        page.insert_text(at, "DRAFT COPY", fontsize=40, morph=(at, pymupdf.Matrix(45)))

    assert lines_of(draw) == [*BODY, "DRAFT COPY"]


def sideways(page: pymupdf.Page) -> None:
    for i, line in enumerate(BODY):
        page.insert_text((100 + 16 * i, 500), line, fontsize=11, rotate=90)


def test_pdf_page_with_rotate_90_keeps_its_lines_in_order() -> None:
    def draw(page: pymupdf.Page) -> None:
        sideways(page)
        page.set_rotation(90)

    assert lines_of(draw) == BODY


def test_pdf_sideways_text_on_an_unrotated_page_keeps_its_lines_in_order() -> None:
    assert lines_of(sideways) == BODY


def test_pdf_large_title_in_two_spans_stays_one_line_above_the_body() -> None:
    def draw(page: pymupdf.Page) -> None:
        page.insert_text((60, 70), "Disaster", fontsize=30)
        x = 60 + pymupdf.get_text_length("Disaster ", fontsize=30)
        page.insert_text((x, 70), "Recovery", fontsize=30, fontname="hebo")
        body(page)

    assert lines_of(draw) == ["Disaster Recovery", *BODY]


def test_pdf_latin_ligatures_become_letters_and_other_symbols_stay() -> None:
    def draw(page: pymupdf.Page) -> None:
        page.insert_font(fontname="F0", fontbuffer=pymupdf.Font("cjk").buffer)  # has the glyphs
        page.insert_text((50, 100), "con\ufb01guration tra\ufb03c 10\u00b2 \u00bd", fontname="F0")

    assert parse_document(pdf_bytes(draw), PDF).text == "configuration traffic 10\u00b2 \u00bd"


def test_clean_text_replaces_only_latin_ligatures() -> None:
    assert clean_text("\ufb00\ufb01\ufb02\ufb03\ufb04\ufb05\ufb06") == "fffiflffifflstst"
    assert clean_text("10\u00b2 \u00bd H\u2082O \u2122") == "10\u00b2 \u00bd H\u2082O \u2122"


def test_scanned_like_pdf_has_no_extractable_text() -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        parse_document(make_pdf(["", ""]), PDF)
    assert str(exc.value) == NO_TEXT


def test_corrupt_pdf_is_unreadable() -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        parse_document(b"%PDF-1.7 garbage", PDF)
    assert str(exc.value) == UNREADABLE


def test_docx_sections_follow_headings_in_document_order() -> None:
    document = docx.Document()
    document.core_properties.title = "Handbook"
    document.add_paragraph("Preface text.")
    document.add_heading("Chapter 1", level=1)
    document.add_paragraph("Intro paragraph.")
    table = document.add_table(rows=2, cols=2)
    for r, row in enumerate(table.rows):
        for c, cell in enumerate(row.cells):
            cell.text = f"r{r}c{c}"
    document.add_paragraph("After table.")
    document.add_heading("Chapter 2", level=1)
    document.add_paragraph("Second body.")

    parsed = parse_document(docx_bytes(document), DOCX)
    assert [s.heading for s in parsed.sections] == [None, "Chapter 1", "Chapter 2"]
    assert section_texts(parsed) == [
        "Preface text.",
        "Chapter 1\nIntro paragraph.\nr0c0 | r0c1\nr1c0 | r1c1\nAfter table.",
        "Chapter 2\nSecond body.",
    ]
    assert all(s.page_number is None for s in parsed.sections)
    assert parsed.title == "Handbook"
    assert parsed.page_count is None


def test_docx_heading_followed_by_heading_folds_into_next_section() -> None:
    document = docx.Document()
    document.add_heading("Part I", level=1)
    document.add_heading("Chapter 1", level=2)
    document.add_paragraph("Body.")
    parsed = parse_document(docx_bytes(document), DOCX)
    assert [s.heading for s in parsed.sections] == ["Chapter 1"]
    assert section_texts(parsed) == ["Part I\nChapter 1\nBody."]


def test_docx_huge_grid_span_is_read_once() -> None:
    document = docx.Document()
    table = document.add_table(rows=1, cols=1)
    table.rows[0].cells[0].text = "merged"
    tc_pr = table._tbl.tr_lst[0].tc_lst[0].get_or_add_tcPr()
    span = OxmlElement("w:gridSpan")
    span.set(qn("w:val"), "3000000")
    tc_pr.append(span)
    parsed = parse_document(docx_bytes(document), DOCX)
    assert parsed.text == "merged"


def test_docx_without_text_fails() -> None:
    document = docx.Document()
    document.add_paragraph("   ")
    with pytest.raises(InvalidDocumentError) as exc:
        parse_document(docx_bytes(document), DOCX)
    assert str(exc.value) == NO_TEXT


def test_txt_is_decoded_with_the_validation_decoder_and_is_one_section() -> None:
    data = "Le café était très agréable.\r\nDeuxième ligne.\n".encode("latin-1")
    parsed = parse_document(data, TXT)
    assert parsed.text == clean_text(decode_text(data))  # one decode path, same guess
    assert "\r" not in parsed.text
    assert [(s.start, s.end, s.page_number, s.heading) for s in parsed.sections] == [
        (0, len(parsed.text), None, None)
    ]


def test_txt_utf8_bom_is_dropped() -> None:
    parsed = parse_document("﻿hello world".encode(), TXT)
    assert parsed.text == "hello world"


def test_txt_with_nul_is_rejected_by_the_shared_decoder() -> None:
    with pytest.raises(InvalidDocumentError):
        parse_document(b"abc\x00def", TXT)


def test_unknown_mime_type_is_unreadable() -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        parse_document(b"x", "image/png")
    assert str(exc.value) == UNREADABLE


@pytest.mark.parametrize("kind", ["pdf", "docx", "txt"])
def test_text_cap_stops_extraction(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parse_module, "MAX_TEXT_CHARS", 50)
    if kind == "pdf":
        data, mime = make_pdf(["x" * 30] * 5), PDF
    elif kind == "docx":
        document = docx.Document()
        for _ in range(5):
            document.add_paragraph("y" * 30)
        data, mime = docx_bytes(document), DOCX
    else:
        data, mime = b"z" * 51, TXT
    with pytest.raises(InvalidDocumentError) as exc:
        parse_document(data, mime)
    assert str(exc.value) == TOO_LONG


def test_section_offsets_index_the_cleaned_text() -> None:
    document = docx.Document()
    document.add_paragraph("Alpha  \n\n\n\nbeta")
    document.add_heading("Next", level=1)
    document.add_paragraph("Gamma")
    parsed = parse_document(docx_bytes(document), DOCX)
    assert section_texts(parsed) == ["Alpha\n\nbeta", "Next\nGamma"]
    assert parsed.text[parsed.sections[1].start - 2 : parsed.sections[1].start] == "\n\n"


def test_docx_headings_resolved_without_per_paragraph_style_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = docx.Document()
    document.add_paragraph("Before.")
    document.add_heading("Title Page", level=0)  # style "Title"
    document.add_paragraph("Under title.")
    document.add_heading("Section A", level=2)
    document.add_paragraph("Body A.", style="List Bullet")  # a non-default, non-heading style
    data = docx_bytes(document)

    def forbidden(self: Paragraph) -> None:
        raise AssertionError("paragraph.style must not be used per paragraph")

    monkeypatch.setattr(Paragraph, "style", property(forbidden))
    parsed = parse_document(data, DOCX)
    assert [s.heading for s in parsed.sections] == [None, "Title Page", "Section A"]
    assert section_texts(parsed)[2] == "Section A\nBody A."
