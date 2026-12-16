"""Server-built citations (rule 4): numbers come from the answer, everything else from rows."""

import re
from uuid import UUID

from pydantic import BaseModel

from app.core.retrieval import RetrievedChunk

# [1], [2, 3], [1-3] (hyphen or en dash), [Source 1], [Sources 1, 2], [1, 3-4]. At most 4 digits
# per number, so a pathological answer stays cheap to scan. Same pattern in the frontend
# (src/chat/citations.ts); both are tested against fixtures/citation_cases.json. Explicit
# [0-9] and [ \t]: Python's \d and \s accept more Unicode than JavaScript's.
_NUMBER_OR_RANGE = r"[0-9]{1,4}(?:[ \t]*[-\u2013][ \t]*[0-9]{1,4})?"
_CITATION = re.compile(
    rf"\[(?:sources?[ \t]+)?({_NUMBER_OR_RANGE}(?:[ \t]*,[ \t]*{_NUMBER_OR_RANGE})*)\]",
    re.IGNORECASE,
)
_RANGE = re.compile(r"([0-9]+)[ \t]*[-\u2013][ \t]*([0-9]+)")


def expand(part: str, count: int) -> list[int] | None:
    """The source numbers one group part stands for, or None if it is not a valid citation.

    A single number must be in 1..count. A range is all-or-nothing: expanded only when
    lo <= hi and every number is in 1..count (so it is at most ``count`` long), else invalid.
    """
    if m := _RANGE.fullmatch(part.strip()):
        lo, hi = int(m.group(1)), int(m.group(2))
        return list(range(lo, hi + 1)) if 1 <= lo <= hi <= count else None
    n = int(part)
    return [n] if 1 <= n <= count else None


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
        for part in match.group(1).split(","):
            numbers = expand(part, len(chunks))
            if numbers is None:
                invalid += 1
                continue
            for n in numbers:
                if n not in cited:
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
