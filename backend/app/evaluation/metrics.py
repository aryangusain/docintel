"""Retrieval metrics over character spans. Pure functions, no I/O.

An evidence item is a list of alternative Spans (the same text can occur more than once on its
page); covering any one of them covers the item. Coverage ignores whitespace: chunks are
trimmed, so the whitespace between two neighboring chunks belongs to neither.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class ChunkRange:
    document_id: UUID
    start: int  # inclusive offset into the cleaned document text
    end: int  # exclusive


@dataclass(frozen=True)
class Span:
    document_id: UUID
    start: int  # first non-whitespace character of the evidence
    end: int  # one past its last non-whitespace character
    runs: tuple[tuple[int, int], ...]  # the non-whitespace runs inside [start, end)
    split: bool  # no single stored chunk contains the whole span


Item = Sequence[Span]  # alternatives; any one covered covers the item


def merged_intervals(ranges: Sequence[ChunkRange], document_id: UUID) -> list[tuple[int, int]]:
    """The union of the document's chunk ranges; touching ranges join."""
    out: list[tuple[int, int]] = []
    for start, end in sorted((r.start, r.end) for r in ranges if r.document_id == document_id):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def covered(ranges: Sequence[ChunkRange], span: Span) -> bool:
    """Every non-whitespace run of the span lies inside the union of the ranges."""
    intervals = merged_intervals(ranges, span.document_id)
    return all(any(s <= rs and re_ <= e for s, e in intervals) for rs, re_ in span.runs)


def is_relevant(chunk: ChunkRange, spans: Sequence[Span]) -> bool:
    """Contains a full span; overlap counts only for a span no stored chunk contains."""
    for span in spans:
        if chunk.document_id != span.document_id:
            continue
        if chunk.start <= span.start and span.end <= chunk.end:
            return True
        if span.split and any(max(rs, chunk.start) < min(re_, chunk.end) for rs, re_ in span.runs):
            return True
    return False


def recall_at_k(ranked: Sequence[ChunkRange], items: Sequence[Item], k: int) -> float:
    """Share of evidence items covered by the top k; each item counts once."""
    if not items:
        raise ValueError("recall needs at least one evidence item")
    top = ranked[:k]
    return sum(any(covered(top, span) for span in item) for item in items) / len(items)


def precision_at_k(ranked: Sequence[ChunkRange], items: Sequence[Item], k: int) -> float:
    """Relevant chunks in the top k divided by k, even when fewer chunks came back."""
    spans = [span for item in items for span in item]
    return sum(is_relevant(chunk, spans) for chunk in ranked[:k]) / k


def reciprocal_rank(ranked: Sequence[ChunkRange], items: Sequence[Item]) -> float:
    spans = [span for item in items for span in item]
    return next((1 / rank for rank, c in enumerate(ranked, 1) if is_relevant(c, spans)), 0.0)


def percentile(values: list[float], pct: int) -> float:
    """Linear interpolation between closest ranks (statistics.quantiles, inclusive)."""
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[pct - 1]
