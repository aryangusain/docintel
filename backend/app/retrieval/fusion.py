"""Merge ranked lists of chunk ids: Reciprocal Rank Fusion, or plain rank interleaving."""

from collections.abc import Sequence
from uuid import UUID


def rrf(rankings: Sequence[Sequence[UUID]], k: int) -> list[tuple[UUID, float]]:
    """``(chunk_id, score)`` best first, where score = sum of 1 / (k + rank), ranks from 1.

    An id in several lists is merged into one entry. Ties go to the best single rank, then
    to the chunk id, so the order never depends on the order of the input lists.
    """
    if k < 1:
        raise ValueError("k must be >= 1")
    scores: dict[UUID, float] = {}
    best_rank: dict[UUID, int] = {}
    for ranking in rankings:
        seen: set[UUID] = set()
        for rank, chunk_id in enumerate(ranking, start=1):
            if chunk_id in seen:  # a list repeating an id counts it once, at its best rank
                continue
            seen.add(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
            best_rank[chunk_id] = min(best_rank.get(chunk_id, rank), rank)
    return sorted(scores.items(), key=lambda item: (-item[1], best_rank[item[0]], str(item[0])))


def interleave(rankings: Sequence[Sequence[UUID]]) -> list[UUID]:
    """Rank 1 of each list in turn, then rank 2, ...; an id already taken is skipped."""
    merged: list[UUID] = []
    seen: set[UUID] = set()
    for rank in range(max((len(r) for r in rankings), default=0)):
        for ranking in rankings:
            if rank < len(ranking) and ranking[rank] not in seen:
                seen.add(ranking[rank])
                merged.append(ranking[rank])
    return merged
