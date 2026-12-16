from uuid import uuid4

import pytest

from app.core.evaluation import CorpusChunk
from app.evaluation.golden import ExpectedSource, GoldenItem
from app.evaluation.mapping import (
    NOT_COVERED,
    CorpusMismatchError,
    CorpusSection,
    CorpusText,
    map_evidence,
)

DOC = uuid4()
PAGE1 = "Intro: the pump  is\nserviced monthly."
PAGE2 = "The pump is serviced\nevery 37 days. Ceramic impeller. Ceramic impeller."
TEXT = PAGE1 + "\n\n" + PAGE2
P2 = len(PAGE1) + 2
PDF = CorpusText(
    DOC,
    "manual.pdf",
    TEXT,
    (CorpusSection(1, None, 0, len(PAGE1)), CorpusSection(2, None, P2, len(TEXT))),
)


def chunk(start: int, end: int, index: int = 0, doc: CorpusText = PDF) -> CorpusChunk:
    return CorpusChunk(
        chunk_id=uuid4(),
        document_id=doc.document_id,
        chunk_index=index,
        page_number=None,
        section=None,
        char_start=start,
        char_end=end,
        text=doc.text[start:end],
    )


WHOLE = [chunk(0, len(PAGE1), 0), chunk(P2, len(TEXT), 1)]


def item(*sources: dict, related: tuple[dict, ...] = ()) -> GoldenItem:
    return GoldenItem(
        id="DI-001",
        category="exact_match",
        question="q",
        expected_answer="a",
        answerable=True,
        expected_sources=[ExpectedSource(file="manual.pdf", **s) for s in sources],
        related_context=[ExpectedSource(file="manual.pdf", **s) for s in related],
    )


def test_evidence_on_the_stated_page_maps_to_original_offsets() -> None:
    mapping = map_evidence([item({"page": 1, "evidence": "pump is serviced"})], [PDF], WHOLE)
    assert mapping.unmapped == []
    [[span]] = mapping.spans["DI-001"]
    assert TEXT[span.start : span.end] == "pump  is\nserviced"  # whitespace and line break
    assert span.runs == (
        (span.start, span.start + 4),
        (span.start + 6, span.start + 8),
        (span.start + 9, span.end),
    )
    assert not span.split


def test_text_on_another_page_is_unmapped_with_where_it_was_found() -> None:
    mapping = map_evidence([item({"page": 1, "evidence": "every 37 days"})], [PDF], WHOLE)
    [u] = mapping.unmapped
    assert (u.item_id, u.where, u.related) == ("DI-001", 1, False)
    assert "found at [2]" in u.reason


def test_several_occurrences_are_alternatives() -> None:
    mapping = map_evidence([item({"page": 2, "evidence": "Ceramic impeller."})], [PDF], WHOLE)
    [spans] = mapping.spans["DI-001"]
    assert [TEXT[s.start : s.end] for s in spans] == ["Ceramic impeller."] * 2


def test_docx_section() -> None:
    doc_id = uuid4()
    text = "Leave\nStaff get six days.\n\nPay\nMonthly."
    docx = CorpusText(
        doc_id,
        "manual.pdf",
        text,
        (CorpusSection(None, "Leave", 0, 25), CorpusSection(None, "Pay", 27, len(text))),
    )
    chunks = [chunk(0, 25, 0, docx), chunk(27, len(text), 1, docx)]
    mapping = map_evidence([item({"section": "Leave", "evidence": "six days"})], [docx], chunks)
    assert mapping.unmapped == []
    wrong = map_evidence([item({"section": "Pay", "evidence": "six days"})], [docx], chunks)
    assert "found at ['Leave']" in wrong.unmapped[0].reason


def test_split_across_two_trimmed_chunks_is_covered_and_flagged_split() -> None:
    newline = TEXT.index("\nevery")
    chunks = [chunk(0, len(PAGE1), 0), chunk(P2, newline, 1), chunk(newline + 1, len(TEXT), 2)]
    mapping = map_evidence([item({"page": 2, "evidence": "serviced every 37"})], [PDF], chunks)
    assert mapping.unmapped == []
    [[span]] = mapping.spans["DI-001"]
    assert span.split


def test_evidence_the_stored_chunks_do_not_cover_is_unmapped() -> None:
    gap = TEXT.index("37")
    chunks = [chunk(0, len(PAGE1), 0), chunk(P2, gap, 1), chunk(gap + 2, len(TEXT), 2)]
    mapping = map_evidence([item({"page": 2, "evidence": "every 37 days"})], [PDF], chunks)
    assert [u.reason for u in mapping.unmapped] == [NOT_COVERED]


def test_related_context_is_validated_but_not_used() -> None:
    mapping = map_evidence(
        [item({"page": 2, "evidence": "37 days"}, related=({"page": 2, "evidence": "absent"},))],
        [PDF],
        WHOLE,
    )
    assert len(mapping.spans["DI-001"]) == 1
    [u] = mapping.unmapped
    assert u.related and u.reason == "evidence not found in the document"


def test_unknown_file_is_unmapped() -> None:
    other = GoldenItem.model_validate(
        {
            **item({"page": 1, "evidence": "x"}).model_dump(),
            "expected_sources": [{"file": "missing.pdf", "page": 1, "evidence": "x"}],
        }
    )
    assert (
        map_evidence([other], [PDF], WHOLE).unmapped[0].reason == "file not in the indexed corpus"
    )


def test_a_chunk_that_differs_from_the_parsed_text_stops_the_run() -> None:
    bad = WHOLE[0].model_copy(update={"text": "changed"})
    with pytest.raises(CorpusMismatchError, match="re-index"):
        map_evidence([item({"page": 1, "evidence": "pump"})], [PDF], [bad])
