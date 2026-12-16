import json
import uuid
from pathlib import Path

import pytest

from app.core.retrieval import RetrievedChunk
from app.generation.citations import extract_citations


def rows(n: int) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            chunk_id=uuid.uuid4(),
            document_id=uuid.uuid4(),
            filename=f"doc{i}.pdf",
            page_number=i,
            section=f"S{i}",
            char_start=i * 100,
            char_end=i * 100 + 50,
            text=f"chunk {i}\n\n text " + "x" * 400,
            token_count=10,
        )
        for i in range(1, n + 1)
    ]


def test_fields_come_from_rows_in_first_appearance_order() -> None:
    chunks = rows(3)
    citations, invalid = extract_citations("B [2]. A [1]. B again [2].", chunks)
    assert invalid == 0
    assert [c.n for c in citations] == [2, 1]
    second = chunks[1]
    c = citations[0]
    assert (c.chunk_id, c.document_id, c.filename) == (
        second.chunk_id,
        second.document_id,
        second.filename,
    )
    assert (c.page_number, c.section, c.char_start, c.char_end) == (2, "S2", 200, 250)
    assert c.snippet == second.text  # the whole chunk, unchanged


def test_invalid_numbers_are_dropped_and_counted() -> None:
    citations, invalid = extract_citations("x [0] y [3] z [9] w [1]", rows(2))
    assert [c.n for c in citations] == [1]
    assert invalid == 3


def test_comma_lists_and_adjacent_brackets() -> None:
    citations, invalid = extract_citations("a [1, 3] b [2][3] c [1,4]", rows(3))
    assert [c.n for c in citations] == [1, 3, 2]
    assert invalid == 1


def test_non_citations_are_ignored() -> None:
    citations, invalid = extract_citations("[a] [1.5] [ 1 ] [12345] [] [-1] text", rows(2))
    assert citations == [] and invalid == 0


def test_no_chunks_means_every_number_is_invalid() -> None:
    assert extract_citations("[1]", []) == ([], 1)


def test_pathological_answer_is_fast() -> None:
    citations, _ = extract_citations("[1," * 50_000 + "[1]", rows(1))
    assert [c.n for c in citations] == [1]


def test_evidence_after_character_300_is_in_the_snippet() -> None:
    filler = "Quarterly budgets are reviewed by the finance committee. " * 30
    text = filler + "The Zephyr pump is serviced every 37 days."
    assert text.index("Zephyr") > 300
    chunk = RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="manual.txt",
        page_number=None,
        section=None,
        char_start=1000,
        char_end=1000 + len(text),
        text=text,
        token_count=10,
    )
    (citation,), _ = extract_citations("Every 37 days [1].", [chunk])
    assert "Zephyr pump is serviced every 37 days" in citation.snippet
    assert len(citation.snippet) == citation.char_end - citation.char_start


FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "citation_cases.json"


@pytest.mark.parametrize(
    "case", json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"], ids=lambda c: c["answer"]
)
def test_shared_fixture_same_cases_as_the_frontend(case: dict) -> None:
    citations, invalid = extract_citations(case["answer"], rows(case["chunks"]))
    assert [c.n for c in citations] == case["valid"]
    assert invalid == case["invalid"]
