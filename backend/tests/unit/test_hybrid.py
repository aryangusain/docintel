import logging
import uuid
from uuid import UUID

import pytest

from app.core.config import RetrievalConfig
from app.core.errors import RerankerBusyError, RerankerLoadError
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


def chunk(name: str, text: str | None = None, tokens: int = 5) -> RetrievedChunk:
    body = text if text is not None else f"secret chunk text {name}"
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="a.txt",
        page_number=None,
        section=None,
        char_start=0,
        char_end=len(body),
        text=body,
        token_count=tokens,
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


class FakeReranker:
    """Keeps the incoming order by default (descending scores), or scores by text."""

    def __init__(
        self, scores: dict[str, float] | None = None, fail: Exception | None = None
    ) -> None:
        self.scores = scores
        self.fail = fail
        self.calls: list[tuple[str, list[str]]] = []

    def score(self, query: str, texts: list[str]) -> list[float]:
        self.calls.append((query, texts))
        if self.fail is not None:
            raise self.fail
        if self.scores is None:
            return [-float(i) for i in range(len(texts))]
        return [self.scores[t] for t in texts]


A, B, C, D = (chunk(n) for n in "abcd")
# Deliberately out of order, as UNION ALL may return them.
RESULT = SearchResult(
    dense=[dense(B, 0.2), dense(C, 0.3), dense(A, 0.1)],
    keyword=[kw(A, 0.5, 1), kw(D, 0.1, 3), kw(B, 0.9, 1)],
)


def run(
    config: RetrievalConfig,
    result: SearchResult = RESULT,
    filters: RetrievalFilters = NO_FILTER,
    reranker: FakeReranker | None = None,
) -> tuple[RetrievalResult, FakeSearch, list[str]]:
    log: list[str] = []
    search = FakeSearch(result, log)
    retriever = HybridRetriever(FakeEmbedder(log), search, reranker or FakeReranker())
    out = retriever.retrieve(USER, QUESTION, config, filters)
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


def test_candidates_are_every_dense_and_keyword_match_once() -> None:
    out, _, _ = run(RetrievalConfig(rerank_candidates=2, final_context_chunks=1))
    assert len(out.chunks) == 1
    assert sorted(str(c.chunk_id) for c in out.candidates) == sorted(
        str(c.chunk_id) for c in (A, B, C, D)
    )
    traced = {i.chunk_id for s in out.trace.stages for i in s.items}
    assert traced == {c.chunk_id for c in out.candidates}


def test_no_matches_is_empty() -> None:
    out, _, _ = run(RetrievalConfig(), SearchResult(dense=[], keyword=[]))
    assert out.chunks == [] and out.candidates == []
    assert all(s.items == [] for s in out.trace.stages)


def test_log_has_counts_and_timings_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.retrieval.hybrid"):
        run(RetrievalConfig())
    (line,) = [r.getMessage() for r in caplog.records]
    assert "mode=rrf" in line and "dense=3" in line and "keyword=3" in line and "final=4" in line
    assert "rerank=ok" in line and "rerank_ms=" in line
    for field in ("dedup_dropped=0", "dedup_ms=", "budget_dropped=0", "budget_ms="):
        assert field in line
    assert QUESTION not in caplog.text and "secret chunk text" not in caplog.text
    assert str(A.chunk_id) not in caplog.text


# --- reranking -----------------------------------------------------------------------------


def test_rerank_reorders_by_logits_including_negative() -> None:
    scores = {A.text: -3.0, B.text: 2.5, C.text: -0.5, D.text: -7.25}
    reranker = FakeReranker(scores)
    out, _, _ = run(RetrievalConfig(), reranker=reranker)
    assert [c.chunk_id for c in out.chunks] == [B.chunk_id, C.chunk_id, A.chunk_id, D.chunk_id]
    stage_ = stage(out, "rerank")
    assert stage_.status == "ok" and stage_.reason is None and stage_.ms is not None
    assert [i.score for i in stage_.items] == [2.5, -0.5, -3.0, -7.25]
    ((query, texts),) = reranker.calls
    assert query == QUESTION and len(texts) == 4  # the fused candidates, in fused order


def test_rerank_sees_only_rerank_candidates() -> None:
    reranker = FakeReranker()
    run(RetrievalConfig(rerank_candidates=2, final_context_chunks=2), reranker=reranker)
    assert len(reranker.calls[0][1]) == 2


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (RerankerBusyError(), "busy"),
        (RerankerLoadError(), "load_failed"),
        (ValueError("secret chunk text in an error"), "error"),
    ],
)
def test_reranker_failure_keeps_the_fused_order(
    caplog: pytest.LogCaptureFixture, error: Exception, reason: str
) -> None:
    with caplog.at_level(logging.INFO, logger="app.retrieval.hybrid"):
        out, _, _ = run(RetrievalConfig(), reranker=FakeReranker(fail=error))
        fused, _, _ = run(RetrievalConfig(use_rerank=False))
    assert [c.chunk_id for c in out.chunks] == [c.chunk_id for c in fused.chunks]
    stage_ = stage(out, "rerank")
    assert (stage_.status, stage_.reason) == ("failed", reason)
    assert all(i.score is None for i in stage_.items)
    assert f"rerank=failed:{reason}" in caplog.text
    assert QUESTION not in caplog.text and "secret chunk text" not in caplog.text


def test_rerank_off_is_skipped_and_not_called() -> None:
    reranker = FakeReranker()
    out, _, _ = run(RetrievalConfig(use_rerank=False), reranker=reranker)
    assert reranker.calls == []
    assert stage(out, "rerank").status == "skipped"


def test_no_candidates_never_calls_the_reranker() -> None:
    reranker = FakeReranker(fail=AssertionError("must not be called"))
    out, _, _ = run(RetrievalConfig(), SearchResult(dense=[], keyword=[]), reranker=reranker)
    assert out.chunks == [] and stage(out, "rerank").status == "skipped"


# --- dedup and budget ------------------------------------------------------------------------

LONG = " ".join(f"word{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(150))


def test_dedup_runs_after_rerank_and_before_the_final_cut() -> None:
    a, copy, b = chunk("a", LONG), chunk("copy", LONG + " "), chunk("b")
    result = SearchResult(dense=[dense(a, 0.1), dense(copy, 0.2), dense(b, 0.3)], keyword=[])
    config = RetrievalConfig(
        use_keyword=False, use_rrf=False, rerank_candidates=3, final_context_chunks=2
    )
    out, _, _ = run(config, result)
    assert [c.chunk_id for c in out.chunks] == [a.chunk_id, b.chunk_id]  # b moved up into 2
    d = stage(out, "dedup")
    assert d.status == "ok" and [i.rank for i in d.items] == [1, 2]
    assert [i.chunk_id for i in stage(out, "rerank").items] == [
        a.chunk_id,
        copy.chunk_id,
        b.chunk_id,
    ]


def test_dedup_off_is_skipped_and_keeps_copies() -> None:
    a, copy = chunk("a", LONG), chunk("copy", LONG)
    result = SearchResult(dense=[dense(a, 0.1), dense(copy, 0.2)], keyword=[])
    config = RetrievalConfig(
        use_keyword=False,
        use_rrf=False,
        use_dedup=False,
        rerank_candidates=2,
        final_context_chunks=2,
    )
    out, _, _ = run(config, result)
    assert len(out.chunks) == 2 and stage(out, "dedup").status == "skipped"


def test_budget_drops_from_the_bottom_after_the_final_cut(caplog: pytest.LogCaptureFixture) -> None:
    big = [chunk(n, tokens=t) for n, t in zip("wxyz", [400, 300, 200, 100], strict=True)]
    result = SearchResult(dense=[dense(c, i / 10) for i, c in enumerate(big)], keyword=[])
    config = RetrievalConfig(
        use_keyword=False,
        use_rrf=False,
        rerank_candidates=4,
        final_context_chunks=4,
        context_token_budget=750,
    )
    with caplog.at_level(logging.INFO, logger="app.retrieval.hybrid"):
        out, _, _ = run(config, result)
    assert [c.chunk_id for c in out.chunks] == [big[0].chunk_id, big[1].chunk_id]
    assert len(stage(out, "final").items) == 4 and len(stage(out, "budget").items) == 2
    assert "budget_dropped=2" in caplog.text and "final=2" in caplog.text
    assert [s.stage for s in out.trace.stages] == [
        "dense",
        "keyword",
        "fusion",
        "rerank",
        "dedup",
        "final",
        "budget",
    ]


# --- SQL text and parameters (no database) -------------------------------------------------


def test_sql_escaping_survives_python_and_question_is_bound() -> None:
    # One backslash and two backslashes must reach Postgres literally.
    assert r"replace(t.lexeme, '\', '\\')" in HYBRID_SEARCH
    assert "%(question)s::text" in HYBRID_SEARCH
    assert "'english'::regconfig" in HYBRID_SEARCH  # same config as chunks.tsv
    assert "to_tsquery(" not in HYBRID_SEARCH  # no second normalization
    params = search_params(USER, [0.5], "it's 'a' | b", NO_FILTER, 20, 0)
    assert params["question"] == "it's 'a' | b" and params["user_id"] == USER
    assert params["mime_types"] is None
    assert HYBRID_SEARCH.count("d.mime_type = any(%(mime_types)s::text[])") == 2  # both halves
    typed = search_params(USER, [0.5], "q", RetrievalFilters(file_types=["pdf", "txt"]), 20, 0)
    assert typed["mime_types"] == ["application/pdf", "text/plain"]
    with pytest.raises(ValueError):
        search_params(USER, [0.5], "q", NO_FILTER, 0, 20)
