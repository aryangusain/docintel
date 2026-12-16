import uuid
from uuid import UUID

import pytest

from app.retrieval.fusion import interleave, rrf


def ids(n: int) -> list[UUID]:
    return sorted((uuid.uuid4() for _ in range(n)), key=str)


def test_rrf_hand_computed_scores() -> None:
    a, b, c, d = ids(4)
    dense = [a, b, c]
    keyword = [d, b, a]  # b: dense 2 + keyword 2; a: dense 1 + keyword 3; d: keyword 1 only
    got = dict(rrf([dense, keyword], k=60))
    assert got[b] == pytest.approx(1 / 62 + 1 / 62)
    assert got[a] == pytest.approx(1 / 61 + 1 / 63)
    assert got[d] == pytest.approx(1 / 61)
    assert got[c] == pytest.approx(1 / 63)
    assert [chunk_id for chunk_id, _ in rrf([dense, keyword], k=60)] == [a, b, d, c]


def test_rrf_k_changes_the_scores() -> None:
    a, b = ids(2)
    assert dict(rrf([[a, b]], k=1)) == {a: pytest.approx(1 / 2), b: pytest.approx(1 / 3)}


def test_rrf_merges_duplicates_into_one_entry() -> None:
    a, b = ids(2)
    got = rrf([[a, b], [a], [a, a]], k=60)  # a repeated inside one list counts once
    assert [chunk_id for chunk_id, _ in got] == [a, b]
    assert got[0][1] == pytest.approx(3 / 61)


def test_rrf_exact_ties_are_deterministic() -> None:
    # Each id is rank 1 in one list: equal scores, equal best rank, so chunk id decides.
    a, b, c = ids(3)
    expected = [a, b, c]
    for order in ([[c], [a], [b]], [[b], [c], [a]], [[a], [b], [c]]):
        assert [chunk_id for chunk_id, _ in rrf(order, k=60)] == expected


def test_rrf_tie_prefers_the_better_single_rank() -> None:
    # k=1: x at rank 1 once = 1/2; y at rank 3 twice = 1/4 + 1/4 = 1/2, exactly equal.
    y, x, p, q, r = ids(5)  # y's id sorts first, so only the best-rank rule puts x ahead
    got = dict(rrf([[x, p, y], [q, r, y]], k=1))
    assert got[x] == got[y] == 0.5
    order = [chunk_id for chunk_id, _ in rrf([[x, p, y], [q, r, y]], k=1)]
    assert order.index(x) < order.index(y)


def test_rrf_empty_and_invalid_k() -> None:
    assert rrf([], k=60) == []
    assert rrf([[], []], k=60) == []
    with pytest.raises(ValueError):
        rrf([[uuid.uuid4()]], k=0)


def test_interleave_alternates_and_skips_taken_ids() -> None:
    a, b, c, d, e = ids(5)
    assert interleave([[a, b, c], [b, d, a, e]]) == [a, b, d, c, e]
    assert interleave([[a], []]) == [a]
    assert interleave([]) == []
