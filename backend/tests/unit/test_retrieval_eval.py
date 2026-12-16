from uuid import uuid4

import pytest

from app.core.config import RetrievalConfig
from app.core.errors import RerankerBusyError, RerankerLoadError
from app.core.retrieval import RetrievalResult, RetrievalTrace, RetrievedChunk, StageTrace
from app.evaluation.golden import ExpectedSource, GoldenItem
from app.evaluation.metrics import Span
from app.evaluation.retrieval_eval import (
    ABLATIONS,
    RERANK_PAUSE_SECONDS,
    RerankFallbackError,
    run_ablations,
    warm_up,
)

DOC = uuid4()
LOAD_PAUSE = 65.0
HIT = RetrievedChunk(
    chunk_id=uuid4(),
    document_id=DOC,
    filename="a.pdf",
    page_number=1,
    section=None,
    char_start=0,
    char_end=50,
    text="x" * 50,
    token_count=10,
)
MISS = HIT.model_copy(update={"chunk_id": uuid4(), "char_start": 100, "char_end": 150})
SPAN = Span(DOC, 10, 20, runs=((10, 20),), split=False)


def golden(id_: str, category: str, answerable: bool = True) -> GoldenItem:
    if not answerable:
        return GoldenItem(
            id=id_,
            category="unanswerable",
            question=id_,
            expected_answer="none",
            answerable=False,
            expected_sources=[],
            unanswerable_type="off_topic",
            expected_rejection_stage="retrieval_threshold",
        )
    return GoldenItem(
        id=id_,
        category=category,  # type: ignore[arg-type]
        question=id_,
        expected_answer="a",
        answerable=True,
        expected_sources=[ExpectedSource(file="a.pdf", page=1, evidence="e")],
    )


ITEMS = [
    golden("DI-001", "exact_match"),
    golden("DI-002", "conceptual"),
    golden("DI-003", "", False),
]
SPANS = {"DI-001": [[SPAN]], "DI-002": [[SPAN]], "DI-003": []}


def result(rerank: str = "ok", reason: str | None = None, chunks=None) -> RetrievalResult:
    stage = StageTrace(stage="rerank", status=rerank, ms=1.0, items=[], reason=reason)  # type: ignore[arg-type]
    trace = RetrievalTrace(embed_ms=1.0, search_ms=1.0, total_ms=7.0, stages=[stage])
    return RetrievalResult(chunks=chunks if chunks is not None else [MISS, HIT], trace=trace)


class FakeRetriever:
    def __init__(self, rerank_results: list[RetrievalResult] | None = None) -> None:
        self.calls: list[tuple[str, RetrievalConfig]] = []
        self.rerank_results = rerank_results or []

    def __call__(self, question: str, config: RetrievalConfig) -> RetrievalResult:
        self.calls.append((question, config))
        if config.use_rerank and self.rerank_results:
            return self.rerank_results.pop(0)
        return result("ok" if config.use_rerank else "skipped")


def run(retrieve: FakeRetriever, sleeps: list[float], items=ITEMS):
    return run_ablations(
        retrieve,
        items,
        SPANS,
        RetrievalConfig(),
        {HIT.chunk_id: 3},
        sleep=sleeps.append,
        load_pause=LOAD_PAUSE,
    )


def test_the_five_ablations_are_the_table() -> None:
    assert {name: tuple(flags.values()) for name, flags in ABLATIONS.items()} == {
        "dense": (False, False, False, False),
        "+keyword": (True, False, False, False),
        "+rrf": (True, True, False, False),
        "+rerank": (True, True, True, False),
        "+dedup": (True, True, True, True),
    }
    assert list(next(iter(ABLATIONS.values()))) == [
        "use_keyword",
        "use_rrf",
        "use_rerank",
        "use_dedup",
    ]


def test_only_answerable_questions_run_and_metrics_are_per_category() -> None:
    retrieve = FakeRetriever()
    out = run(retrieve, [])
    assert len(retrieve.calls) == len(ABLATIONS) * 2
    assert {q for q, _ in retrieve.calls} == {"DI-001", "DI-002"}
    dense = out.metrics["dense"]
    assert dense.overall.n == 2
    assert dense.overall.recall_at_1 == 0.0 and dense.overall.recall_at_3 == 1.0
    assert dense.overall.mrr == 0.5
    assert dense.overall.precision_at_5 == pytest.approx(0.2)
    assert set(dense.by_category) == {"conceptual", "exact_match"}
    assert dense.by_category["exact_match"].n == 1
    first = out.per_query[0]
    assert first.relevant_ranks == [2] and first.covered_items == {"1": [], "3": [0], "5": [0]}
    assert [c.chunk_index for c in first.chunks] == [None, 3]
    assert first.retrieval_ms == 7.0 and first.rerank_attempts == 1


def test_busy_rerank_is_retried_then_recovers() -> None:
    sleeps: list[float] = []
    retrieve = FakeRetriever([result("failed", "busy"), result("failed", "busy")])
    out = run(retrieve, sleeps, ITEMS[:1])
    assert sleeps == [RERANK_PAUSE_SECONDS, RERANK_PAUSE_SECONDS]
    assert [q.rerank_attempts for q in out.per_query if q.ablation == "+rerank"] == [3]


def test_load_failure_waits_longer_than_the_cooldown() -> None:
    sleeps: list[float] = []
    run(FakeRetriever([result("failed", "load_failed")]), sleeps, ITEMS[:1])
    assert sleeps == [LOAD_PAUSE]


def test_rerank_still_failing_after_two_retries_raises() -> None:
    retrieve = FakeRetriever([result("failed", "error")] * 3)
    with pytest.raises(RerankFallbackError, match="error"):
        run(retrieve, [], ITEMS[:1])
    assert sum(c.use_rerank for _, c in retrieve.calls) == 3


def test_skipped_rerank_with_use_rerank_raises_at_once() -> None:
    sleeps: list[float] = []
    retrieve = FakeRetriever([result("skipped", chunks=[])])
    with pytest.raises(RerankFallbackError, match="skipped"):
        run(retrieve, sleeps, ITEMS[:1])
    assert sum(c.use_rerank for _, c in retrieve.calls) == 1 and sleeps == []


def test_no_answerable_questions_is_an_error() -> None:
    with pytest.raises(ValueError):
        run(FakeRetriever(), [], ITEMS[2:])


def test_warm_up_retries_busy_and_load_failures() -> None:
    sleeps: list[float] = []
    outcomes: list[Exception | None] = [RerankerBusyError(), RerankerLoadError(), None]

    def score(query: str, texts: list[str]) -> list[float]:
        error = outcomes.pop(0)
        if error is not None:
            raise error
        return [0.0]

    warm_up(score, sleeps.append, LOAD_PAUSE)
    assert sleeps == [RERANK_PAUSE_SECONDS, LOAD_PAUSE]


def test_warm_up_gives_up_after_three_attempts() -> None:
    sleeps: list[float] = []

    def score(query: str, texts: list[str]) -> list[float]:
        raise RerankerLoadError()

    with pytest.raises(RerankFallbackError, match="load_failed"):
        warm_up(score, sleeps.append, LOAD_PAUSE)
    assert sleeps == [LOAD_PAUSE, LOAD_PAUSE]
