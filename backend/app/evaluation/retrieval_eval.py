"""Retrieval ablations over the answerable golden questions. No Gemini calls.

A config with use_rerank=True is only ever scored with a rerank stage whose status is "ok": a
failed stage (busy timeout, load failure, error) is retried, a skipped one raises at once, and
the run fails rather than save a fallback order as a reranked result.
"""

import statistics
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.core.config import RetrievalConfig
from app.core.errors import RerankerBusyError, RerankerLoadError
from app.core.retrieval import RetrievalResult
from app.evaluation.golden import GoldenItem
from app.evaluation.metrics import (
    ChunkRange,
    Span,
    covered,
    is_relevant,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from app.evaluation.models import AblationMetrics, MetricRow, QueryResult, RankedChunk

_STAGES = ("use_keyword", "use_rrf", "use_rerank", "use_dedup")
ABLATIONS: dict[str, dict[str, bool]] = {
    name: dict(zip(_STAGES, flags, strict=True))
    for name, flags in (
        ("dense", (False, False, False, False)),
        ("+keyword", (True, False, False, False)),
        ("+rrf", (True, True, False, False)),
        ("+rerank", (True, True, True, False)),
        ("+dedup", (True, True, True, True)),
    )
}
K_VALUES = (1, 3, 5)
RERANK_RETRIES = 2
RERANK_PAUSE_SECONDS = 2.0
WARM_UP_ATTEMPTS = 3

Retrieve = Callable[[str, RetrievalConfig], RetrievalResult]
Sleep = Callable[[float], None]


class RerankFallbackError(Exception):
    """A rerank config could not get a successful rerank stage."""


@dataclass(frozen=True)
class RetrievalRun:
    configs: dict[str, RetrievalConfig]
    metrics: dict[str, AblationMetrics]
    per_query: list[QueryResult]


def warm_up(
    score: Callable[[str, list[str]], list[float]], sleep: Sleep, load_pause: float
) -> None:
    """Load the reranker before the first question. ``load_pause`` must exceed its cooldown."""
    reason = ""
    for attempt in range(WARM_UP_ATTEMPTS):
        try:
            score("warm-up", ["warm-up"])
            return
        except RerankerBusyError:
            reason, pause = "busy", RERANK_PAUSE_SECONDS
        except RerankerLoadError:
            reason, pause = "load_failed", load_pause
        if attempt < WARM_UP_ATTEMPTS - 1:
            sleep(pause)
    raise RerankFallbackError(f"reranker warm-up failed: {reason}")


def retrieve_checked(
    retrieve: Retrieve, question: str, config: RetrievalConfig, sleep: Sleep, load_pause: float
) -> tuple[RetrievalResult, int]:
    """The result and the number of attempts; a rerank config only with rerank status "ok"."""
    for attempt in range(1, RERANK_RETRIES + 2):
        result = retrieve(question, config)
        if not config.use_rerank:
            return result, attempt
        stage = next((s for s in result.trace.stages if s.stage == "rerank"), None)
        if stage is None or stage.status == "skipped":
            raise RerankFallbackError("rerank stage skipped or missing with use_rerank=True")
        if stage.status == "ok":
            return result, attempt
        if attempt <= RERANK_RETRIES:
            sleep(load_pause if stage.reason == "load_failed" else RERANK_PAUSE_SECONDS)
    raise RerankFallbackError(f"rerank failed after {RERANK_RETRIES} retries: {stage.reason}")


def run_ablations(
    retrieve: Retrieve,
    items: Sequence[GoldenItem],
    spans: Mapping[str, list[list[Span]]],
    defaults: RetrievalConfig,
    chunk_index: Mapping[UUID, int],
    *,
    sleep: Sleep,
    load_pause: float,
) -> RetrievalRun:
    """Every ablation over the answerable items. Raises instead of returning partial results."""
    answerable = [item for item in items if item.answerable]
    if not answerable:
        raise ValueError("no answerable questions")
    configs = {name: defaults.with_overrides(**flags) for name, flags in ABLATIONS.items()}
    metrics: dict[str, AblationMetrics] = {}
    per_query: list[QueryResult] = []
    for name, config in configs.items():
        scored: list[tuple[str, dict[str, float]]] = []
        for item in answerable:
            result, attempts = retrieve_checked(retrieve, item.question, config, sleep, load_pause)
            ranked = [ChunkRange(c.document_id, c.char_start, c.char_end) for c in result.chunks]
            evidence = spans[item.id]
            flat = [span for alternatives in evidence for span in alternatives]
            values = {f"recall_at_{k}": recall_at_k(ranked, evidence, k) for k in K_VALUES}
            values |= {f"precision_at_{k}": precision_at_k(ranked, evidence, k) for k in K_VALUES}
            values["mrr"] = reciprocal_rank(ranked, evidence)
            scored.append((item.category, values))
            per_query.append(
                QueryResult(
                    question_id=item.id,
                    category=item.category,
                    ablation=name,
                    chunks=[
                        RankedChunk(
                            chunk_id=c.chunk_id,
                            filename=c.filename,
                            page_number=c.page_number,
                            section=c.section,
                            chunk_index=chunk_index.get(c.chunk_id),
                        )
                        for c in result.chunks
                    ],
                    relevant_ranks=[
                        rank for rank, c in enumerate(ranked, 1) if is_relevant(c, flat)
                    ],
                    covered_items={
                        str(k): [
                            i
                            for i, alternatives in enumerate(evidence)
                            if any(covered(ranked[:k], span) for span in alternatives)
                        ]
                        for k in K_VALUES
                    },
                    evidence_items=len(evidence),
                    retrieval_ms=result.trace.total_ms,
                    rerank_attempts=attempts,
                )
            )
        metrics[name] = AblationMetrics(
            overall=_mean([v for _, v in scored]),
            by_category={
                category: _mean([v for c, v in scored if c == category])
                for category in sorted({c for c, _ in scored})
            },
        )
    return RetrievalRun(configs, metrics, per_query)


def _mean(rows: list[dict[str, float]]) -> MetricRow:
    return MetricRow(
        n=len(rows), **{key: statistics.fmean(r[key] for r in rows) for key in rows[0]}
    )
