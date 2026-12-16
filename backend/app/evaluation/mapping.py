"""Map golden evidence to character spans of the indexed corpus. Pure: no parser, no DB.

The CLI re-parses each corpus file with the app's parser and passes the text and sections
here. Every stored chunk must equal its slice of that text (the chunker guarantees it), so
evidence found in the text maps to chunk ranges by offsets alone.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.evaluation import CorpusChunk
from app.evaluation.golden import ExpectedSource, GoldenItem
from app.evaluation.metrics import ChunkRange, Span, covered

NOT_COVERED = "not covered by stored chunks"

SectionText = tuple[int | None, str | None, str]  # (page, heading, normalized text)


class CorpusMismatchError(Exception):
    """A stored chunk differs from the parsed text: the parser changed, re-index the corpus."""


@dataclass(frozen=True)
class CorpusSection:
    page: int | None
    heading: str | None
    start: int  # offsets into CorpusText.text
    end: int


@dataclass(frozen=True)
class CorpusText:
    document_id: UUID
    filename: str
    text: str  # the parser's cleaned full-document text
    sections: tuple[CorpusSection, ...]


@dataclass(frozen=True)
class Unmapped:
    item_id: str
    file: str
    where: int | str
    reason: str
    related: bool  # from related_context (validated only)


@dataclass(frozen=True)
class Mapping:
    spans: dict[str, list[list[Span]]]  # item id -> one list of alternative spans per source
    unmapped: list[Unmapped]


def normalize(text: str) -> str:
    return " ".join(text.split())


def check_source(source: dict, sections: list[SectionText]) -> str | None:
    """None if the evidence is where the source says, else the reason."""
    evidence = normalize(source.get("evidence", ""))
    if not evidence:
        return "empty evidence"
    page, heading = source.get("page"), source.get("section")
    if page is None and heading is None:
        return "neither page nor section given"
    stated = [
        text
        for p, h, text in sections
        if (page is None or p == page) and (heading is None or h == heading)
    ]
    if not stated:
        return f"no parsed {'page' if page is not None else 'section'} {page or heading!r}"
    if any(evidence in text for text in stated):
        return None
    elsewhere = [p if p is not None else h for p, h, text in sections if evidence in text]
    if elsewhere:
        return f"evidence found at {elsewhere}, not at {page or heading!r}"
    # Evidence crossing a page or section boundary.
    if evidence in normalize(" ".join(text for _, _, text in sections)):
        return "evidence spans a page/section boundary"
    return "evidence not found in the document"


def map_evidence(
    items: Sequence[GoldenItem], docs: Sequence[CorpusText], chunks: Sequence[CorpusChunk]
) -> Mapping:
    """Raises CorpusMismatchError if any stored chunk differs from the parsed text."""
    by_id = {d.document_id: d for d in docs}
    for c in chunks:
        doc = by_id.get(c.document_id)
        if doc is None or doc.text[c.char_start : c.char_end] != c.text:
            name = doc.filename if doc else str(c.document_id)
            raise CorpusMismatchError(
                f"chunk {c.chunk_index} of {name} differs from the parsed text: re-index the corpus"
            )
    by_name = {d.filename: d for d in docs}
    ranges: dict[UUID, list[ChunkRange]] = {}
    for c in chunks:
        ranges.setdefault(c.document_id, []).append(
            ChunkRange(c.document_id, c.char_start, c.char_end)
        )

    spans: dict[str, list[list[Span]]] = {}
    unmapped: list[Unmapped] = []
    for item in items:
        spans[item.id] = []
        for related, sources in ((False, item.expected_sources), (True, item.related_context)):
            for source in sources:
                found, reason = _map_source(source, by_name.get(source.file), ranges)
                if reason is not None:
                    where = source.page if source.page is not None else source.section or ""
                    unmapped.append(Unmapped(item.id, source.file, where, reason, related))
                elif not related:
                    spans[item.id].append(found)
    return Mapping(spans, unmapped)


def _map_source(
    source: ExpectedSource, doc: CorpusText | None, ranges: dict[UUID, list[ChunkRange]]
) -> tuple[list[Span], str | None]:
    if doc is None:
        return [], "file not in the indexed corpus"
    sections = [(s.page, s.heading, normalize(doc.text[s.start : s.end])) for s in doc.sections]
    reason = check_source(source.model_dump(), sections)
    if reason is not None:
        return [], reason
    evidence = normalize(source.evidence)
    stored = ranges.get(doc.document_id, [])
    found: list[Span] = []
    for s in doc.sections:
        if (source.page is not None and s.page != source.page) or (
            source.section is not None and s.heading != source.section
        ):
            continue
        for start, end in _occurrences(doc.text, s.start, s.end, evidence):
            runs = tuple(_runs(doc.text, start, end))
            whole = any(r.start <= start and end <= r.end for r in stored)
            found.append(Span(doc.document_id, start, end, runs, split=not whole))
    if not any(covered(stored, span) for span in found):
        return [], NOT_COVERED
    return found, None


def _runs(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Maximal non-whitespace runs in text[start:end] (str.isspace, as str.split uses)."""
    run_start: int | None = None
    for i in range(start, end):
        if text[i].isspace():
            if run_start is not None:
                yield run_start, i
                run_start = None
        elif run_start is None:
            run_start = i
    if run_start is not None:
        yield run_start, end


def _occurrences(text: str, start: int, end: int, evidence: str) -> Iterator[tuple[int, int]]:
    """Original-text (start, end) of every match of normalized evidence in text[start:end]."""
    pieces: list[str] = []
    origin: list[int] = []  # original offset of each normalized character; -1 for a joining space
    for rs, re_ in _runs(text, start, end):
        if pieces:
            pieces.append(" ")
            origin.append(-1)
        pieces.append(text[rs:re_])
        origin.extend(range(rs, re_))
    normalized = "".join(pieces)
    index = normalized.find(evidence)
    while index >= 0:
        # Normalized evidence starts and ends with non-space, so both ends map to real offsets.
        yield origin[index], origin[index + len(evidence) - 1] + 1
        index = normalized.find(evidence, index + 1)
