import logging
import uuid
from uuid import UUID

import pytest

from app.core.config import RetrievalConfig
from app.core.retrieval import (
    RetrievalFilters,
    RetrievalResult,
    RetrievedChunk,
    ScoredChunk,
    SearchResult,
    StageTrace,
)
from app.db.documents import HYBRID_SEARCH, search_params
from app.retrieval.fusion import rrf
from app.retrieval.hybrid import HybridRetriever

USER = uuid.uuid4()
QUESTION = "What does error E-4012 mean?"
NO_FILTER = RetrievalFilters()


def chunk(name: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="a.txt",
        page_number=None,
        section=None,
        char_start=0,
        char_end=len(name),
        text=f"secret chunk text {name}",
        token_count=5,
    )


def dense(c: RetrievedChunk, distance: float) -> ScoredChunk:
    return ScoredChunk(chunk=c, score=distance)


def kw(c: RetrievedChunk, rank: float, matched: int) -> ScoredChunk:
    return ScoredChunk(chunk=c, score=rank, matched_terms=matched)


class FakeEmbedder:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def embed_query(self, text: str) -> list[float]:
        self.log.append("embed")
        return [0.25] * 384


class FakeSearch:
    def __init__(self, result: SearchResult, log: list[str]) -> None:
        self.result = result
        self.log = log
        self.calls: list[tuple[UUID, str, RetrievalFilters, int, int]] = []

    def search(
        self,
        user_id: UUID,
        embedding: list[float],
        question: str,
        filters: RetrievalFilters,
        dense_limit: int,
        keyword_limit: int,
    ) -> SearchResult:
        self.log.append("search")
        assert embedding == [0.25] * 384
        self.calls.append((user_id, question, filters, dense_limit, keyword_limit))
        return self.result


A, B, C, D = (chunk(n) for n in "abcd")
# Deliberately out of order, as UNION ALL may return them.
RESULT = SearchResult(
    dense=[dense(B, 0.2), dense(C, 0.3), dense(A, 0.1)],
    keyword=[kw(A, 0.5, 1), kw(D, 0.1, 3), kw(B, 0.9, 1)],
)


def run(
    config: RetrievalConfig, result: SearchResult = RESULT, filters: RetrievalFilters = NO_FILTER
) -> tuple[RetrievalResult, FakeSearch, list[str]]:
    log: list[str] = []
    search = FakeSearch(result, log)
    out = HybridRetriever(FakeEmbedder(log), search).retrieve(USER, QUESTION, config, filters)
    return out, search, log


def stage(out: RetrievalResult, name: str) -> StageTrace:
    (found,) = [s for s in out.trace.stages if s.stage == name]
    return found


def test_embeds_before_search_and_passes_limits_and_filters() -> None:
    filters = RetrievalFilters(document_ids=[uuid.uuid4()])
    config = RetrievalConfig(dense_candidates=12, keyword_candidates=7)
    _, search, log = run(config, filters=filters)
    assert log == ["embed", "search"]
    assert search.calls == [(USER, QUESTION, filters, 12, 7)]


def test_rows_are_sorted_by_the_sql_keys() -> None:
    out, _, _ = run(RetrievalConfig())
    assert [i.chunk_id for i in stage(out, "dense").items] == [A.chunk_id, B.chunk_id, C.chunk_id]
    # matched terms first (D has 3), then ts_rank_cd (B 0.9 before A 0.5)
    assert [i.chunk_id for i in stage(out, "keyword").items] == [
        D.chunk_id,
        B.chunk_id,
        A.chunk_id,
    ]


def test_trace_scores_are_higher_is_better_and_ranks_start_at_1() -> None:
    out, _, _ = run(RetrievalConfig())
    d = stage(out, "dense").items
    assert [i.rank for i in d] == [1, 2, 3]
    assert [i.score for i in d] == pytest.approx([0.9, 0.8, 0.7])  # 1 - distance
    k = stage(out, "keyword").items
    assert [(i.score, i.matched_terms) for i in k] == [(0.1, 3), (0.9, 1), (0.5, 1)]
    assert stage(out, "dense").ms is None and stage(out, "keyword").ms is None
    assert out.trace.search_ms >= 0 and out.trace.total_ms >= out.trace.search_ms


def test_rrf_mode() -> None:
    out, _, _ = run(RetrievalConfig(rrf_k=60))
    expected = rrf(
        [[A.chunk_id, B.chunk_id, C.chunk_id], [D.chunk_id, B.chunk_id, A.chunk_id]], k=60
    )
    fusion = stage(out, "fusion")
    assert fusion.status == "ok"
    assert [(i.chunk_id, i.score) for i in fusion.items] == expected
    # A: 1/61 + 1/63, B: 2/62, D: 1/61, C: 1/63
    assert [c.chunk_id for c in out.chunks] == [A.chunk_id, B.chunk_id, D.chunk_id, C.chunk_id]


def test_interleave_mode_without_rrf() -> None:
    out, _, _ = run(RetrievalConfig(use_rrf=False))
    assert [c.chunk_id for c in out.chunks] == [A.chunk_id, D.chunk_id, B.chunk_id, C.chunk_id]
    assert all(i.score is None for i in stage(out, "fusion").items)


def test_dense_only_mode_skips_keyword() -> None:
    result = SearchResult(dense=RESULT.dense, keyword=[])
    out, search, _ = run(RetrievalConfig(use_keyword=False, use_rrf=False), result)
    assert search.calls[0][4] == 0  # keyword_limit 0: keyword half returns nothing
    assert stage(out, "keyword").status == "skipped"
    assert stage(out, "fusion").status == "skipped"
    assert [c.chunk_id for c in out.chunks] == [A.chunk_id, B.chunk_id, C.chunk_id]


def test_cut_to_rerank_candidates_then_final() -> None:
    config = RetrievalConfig(rerank_candidates=3, final_context_chunks=2)
    out, _, _ = run(config)
    assert len(stage(out, "fusion").items) == 3
    assert [i.rank for i in stage(out, "final").items] == [1, 2]
    assert len(out.chunks) == 2


def test_no_matches_is_empty() -> None:
    out, _, _ = run(RetrievalConfig(), SearchResult(dense=[], keyword=[]))
    assert out.chunks == []
    assert all(s.items == [] for s in out.trace.stages)


def test_log_has_counts_and_timings_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.retrieval.hybrid"):
        run(RetrievalConfig())
    (line,) = [r.getMessage() for r in caplog.records]
    assert "mode=rrf" in line and "dense=3" in line and "keyword=3" in line and "final=4" in line
    assert QUESTION not in caplog.text and "secret chunk text" not in caplog.text
    assert str(A.chunk_id) not in caplog.text


# --- SQL text and parameters (no database) -------------------------------------------------


def test_sql_escaping_survives_python_and_question_is_bound() -> None:
    # One backslash and two backslashes must reach Postgres literally.
    assert r"replace(t.lexeme, '\', '\\')" in HYBRID_SEARCH
    assert "%(question)s::text" in HYBRID_SEARCH
    assert "'english'::regconfig" in HYBRID_SEARCH  # same config as chunks.tsv
    assert "to_tsquery(" not in HYBRID_SEARCH  # no second normalization
    params = search_params(USER, [0.5], "it's 'a' | b", NO_FILTER, 20, 0)
    assert params["question"] == "it's 'a' | b" and params["user_id"] == USER
    with pytest.raises(ValueError):
        search_params(USER, [0.5], "q", NO_FILTER, 0, 20)
