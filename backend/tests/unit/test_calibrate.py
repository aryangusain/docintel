import uuid

from app.core.retrieval import RetrievalTrace, StageTrace, TraceItem
from scripts.calibrate_threshold import overlap, recommend, stats, top_score
from scripts.check_golden import check_source


def trace(status: str, scores: list[float | None]) -> RetrievalTrace:
    items = [TraceItem(chunk_id=uuid.uuid4(), rank=i + 1, score=s) for i, s in enumerate(scores)]
    stage = StageTrace(stage="rerank", status=status, ms=1.0, items=items)  # type: ignore[arg-type]
    return RetrievalTrace(embed_ms=0, search_ms=0, total_ms=0, stages=[stage])


def test_top_score_only_from_a_successful_rerank() -> None:
    assert top_score(trace("ok", [3.5, 1.0])) == 3.5
    assert top_score(trace("failed", [None])) is None
    assert top_score(trace("skipped", [None])) is None
    assert top_score(trace("ok", [])) is None


def test_stats_overlap_and_threshold() -> None:
    assert stats([3.0, 1.0, 2.0]) == (1.0, 2.0, 3.0)
    assert overlap([1.0, 5.0], [4.0, 9.0]) == (4.0, 5.0)
    assert overlap([1.0, 2.0], [3.0, 4.0]) is None
    assert recommend([2.0, -1.5, 4.0], margin=1.0) == -2.5


def test_check_source_page_section_and_whitespace() -> None:
    sections = [(1, None, "alpha beta"), (2, None, "gamma delta"), (None, "1.1 Leave", "six days")]
    assert check_source({"page": 2, "evidence": "gamma\n  delta"}, sections) is None
    assert "found at [1]" in (check_source({"page": 2, "evidence": "alpha"}, sections) or "")
    assert check_source({"section": "1.1 Leave", "evidence": "six days"}, sections) is None
    assert "spans" in (check_source({"page": 1, "evidence": "beta gamma"}, sections) or "")
