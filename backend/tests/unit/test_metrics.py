from uuid import uuid4

import pytest

from app.evaluation.metrics import (
    ChunkRange,
    Span,
    covered,
    is_relevant,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)

DOC = uuid4()
OTHER = uuid4()
# "The pump is serviced\nevery 37 days." Two trimmed chunks leave the "\n" at 20 uncovered.
TEXT = "The pump is serviced\nevery 37 days."
A = ChunkRange(DOC, 0, 20)  # "The pump is serviced"
B = ChunkRange(DOC, 21, 35)  # "every 37 days."
EVIDENCE_START = TEXT.index("serviced")
EVIDENCE_END = TEXT.index("37") + 2
SPLIT = Span(
    DOC,
    EVIDENCE_START,
    EVIDENCE_END,
    runs=((EVIDENCE_START, 20), (21, 26), (27, EVIDENCE_END)),
    split=True,
)
INSIDE = Span(DOC, 4, 8, runs=((4, 8),), split=False)  # "pump", inside chunk A


def test_split_evidence_needs_both_trimmed_chunks() -> None:
    assert not covered([A], SPLIT)
    assert covered([A, B], SPLIT)  # the uncovered "\n" between them is ignored
    assert recall_at_k([A, B], [[SPLIT]], 1) == 0.0
    assert recall_at_k([A, B], [[SPLIT]], 2) == 1.0
    assert recall_at_k([B, ChunkRange(OTHER, 0, 20)], [[SPLIT]], 2) == 0.0  # wrong document


def test_overlapping_chunks_count_an_item_once() -> None:
    overlap = ChunkRange(DOC, 2, 15)
    assert recall_at_k([A, overlap], [[INSIDE]], 2) == 1.0
    assert recall_at_k([A, overlap], [[INSIDE], [SPLIT]], 2) == 0.5


def test_any_alternative_span_covers_the_item() -> None:
    elsewhere = Span(DOC, 30, 34, runs=((30, 34),), split=False)
    assert recall_at_k([B], [[INSIDE, elsewhere]], 1) == 1.0


def test_relevance_containment_or_overlap_only_for_split_spans() -> None:
    assert is_relevant(A, [INSIDE])
    assert not is_relevant(ChunkRange(DOC, 6, 20), [INSIDE])  # partial overlap, not split
    assert is_relevant(B, [SPLIT])  # no chunk holds SPLIT whole: overlap counts
    assert not is_relevant(ChunkRange(DOC, 20, 21), [SPLIT])  # only whitespace overlaps
    assert not is_relevant(ChunkRange(OTHER, 0, 35), [INSIDE, SPLIT])


def test_precision_divides_by_k() -> None:
    assert precision_at_k([A], [[INSIDE]], 5) == pytest.approx(0.2)
    assert precision_at_k([B, A], [[INSIDE]], 1) == 0.0


def test_reciprocal_rank() -> None:
    assert reciprocal_rank([B, A], [[INSIDE]]) == 0.5
    assert reciprocal_rank([B], [[INSIDE]]) == 0.0
    assert reciprocal_rank([], [[INSIDE]]) == 0.0


def test_recall_without_items_is_an_error() -> None:
    with pytest.raises(ValueError):
        recall_at_k([A], [], 1)
