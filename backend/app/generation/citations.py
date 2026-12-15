"""Server-built citations (rule 4): numbers come from the answer, everything else from rows."""

import re
from uuid import UUID

from pydantic import BaseModel

from app.core.retrieval import RetrievedChunk

# [1], [2, 3]; at most 4 digits each, so a pathological answer stays cheap to scan.
_CITATION = re.compile(r"\[(\d{1,4}(?:\s*,\s*\d{1,4})*)\]")


class Citation(BaseModel):
    n: int
    chunk_id: UUID
    document_id: UUID
    filename: str
    page_number: int | None
    section: str | None
    snippet: str
    char_start: int
    char_end: int


def extract_citations(answer: str, chunks: list[RetrievedChunk]) -> tuple[list[Citation], int]:
    """Valid citations in first-appearance order, and how many cited numbers were invalid."""
    cited: list[int] = []
    invalid = 0
    for match in _CITATION.finditer(answer):
        for raw in match.group(1).split(","):
            n = int(raw)
            if not 1 <= n <= len(chunks):
                invalid += 1
            elif n not in cited:
                cited.append(n)
    return [_citation(n, chunks[n - 1]) for n in cited], invalid


def _citation(n: int, chunk: RetrievedChunk) -> Citation:
    return Citation(
        n=n,
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        filename=chunk.filename,
        page_number=chunk.page_number,
        section=chunk.section,
        # The whole chunk: a prefix can hide the evidence. The UI shortens it for display.
        snippet=chunk.text,
        char_start=chunk.char_start,
        char_end=chunk.char_end,
    )
