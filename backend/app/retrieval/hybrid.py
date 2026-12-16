"""Hybrid retrieval: dense + keyword search in one DB call, merged, cut to the final context.

Pipeline: embed → search (dense, keyword) → merge (RRF, interleave, or dense only) → cut to
``rerank_candidates`` → rerank → dedup → top ``final_context_chunks`` → token budget. Every
stage is recorded in the trace. If the reranker fails, the merged order is kept and the trace
says why.
"""

import logging
import time
from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from app.core.config import RetrievalConfig
from app.core.embedding import Embedder
from app.core.errors import RerankerBusyError, RerankerLoadError
from app.core.retrieval import (
    ChunkSearch,
    Reranker,
    RetrievalFilters,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    ScoredChunk,
    StageTrace,
    TraceItem,
)
from app.retrieval.context import apply_budget, dedup
from app.retrieval.fusion import interleave, rrf
from app.retrieval.rerank import rerank

logger = logging.getLogger(__name__)


def sort_dense(rows: Sequence[ScoredChunk]) -> list[ScoredChunk]:
    """Closest first, as the SQL orders it (UNION ALL does not keep that order)."""
    return sorted(rows, key=lambda r: (r.score, str(r.chunk.chunk_id)))


def sort_keyword(rows: Sequence[ScoredChunk]) -> list[ScoredChunk]:
    """Most distinct question lexemes, then ts_rank_cd, then chunk id: the SQL's keys."""
    return sorted(rows, key=lambda r: (-(r.matched_terms or 0), -r.score, str(r.chunk.chunk_id)))


class HybridRetriever:
    def __init__(self, embedder: Embedder, search: ChunkSearch, reranker: Reranker) -> None:
        self._embedder = embedder
        self._search = search
        self._reranker = reranker

    def retrieve(
        self,
        user_id: UUID,
        question: str,
        config: RetrievalConfig,
        filters: RetrievalFilters,
    ) -> RetrievalResult:
        start = time.perf_counter()
        embedding = self._embedder.embed_query(question)  # before any DB transaction opens
        embedded = time.perf_counter()
        found = self._search.search(
            user_id,
            embedding,
            question,
            filters,
            config.dense_candidates,
            config.keyword_candidates if config.use_keyword else 0,
        )
        searched = time.perf_counter()

        dense = sort_dense(found.dense)
        keyword = sort_keyword(found.keyword)
        chunks: dict[UUID, RetrievedChunk] = {r.chunk.chunk_id: r.chunk for r in dense + keyword}
        dense_ids = [r.chunk.chunk_id for r in dense]
        keyword_ids = [r.chunk.chunk_id for r in keyword]
        stages = [
            StageTrace(
                stage="dense",
                status="ok",
                ms=None,
                # Similarity, so every stage is higher-is-better; the SQL orders by distance.
                items=[_item(r.chunk.chunk_id, i, 1.0 - r.score) for i, r in enumerate(dense)],
            ),
            StageTrace(
                stage="keyword",
                status="ok" if config.use_keyword else "skipped",
                ms=None,
                items=[
                    _item(r.chunk.chunk_id, i, r.score, r.matched_terms)
                    for i, r in enumerate(keyword)
                ],
            ),
        ]

        t = time.perf_counter()
        merged: list[tuple[UUID, float | None]]
        if not config.use_keyword:
            mode = "dense"
            merged = [(chunk_id, None) for chunk_id in dense_ids]
        elif config.use_rrf:
            mode = "rrf"
            merged = list(rrf([dense_ids, keyword_ids], config.rrf_k))
        else:
            mode = "interleave"
            merged = [(chunk_id, None) for chunk_id in interleave([dense_ids, keyword_ids])]
        merged = merged[: config.rerank_candidates]
        stages.append(_stage("fusion", merged, t, skipped=not config.use_keyword))

        t = time.perf_counter()
        rerank_status = "skipped"
        if config.use_rerank and merged:
            reason: Literal["busy", "load_failed", "error"] | None = None
            try:
                ranked = rerank(self._reranker, question, [chunks[cid] for cid, _ in merged])
                merged = [(c.chunk_id, score) for c, score in ranked]
                rerank_status = "ok"
            except RerankerBusyError:
                reason = "busy"
            except RerankerLoadError:
                reason = "load_failed"
            except Exception as exc:  # any model failure: keep the merged order
                reason = "error"
                logger.warning("rerank failed: %s", type(exc).__name__)  # type only, no text
            if reason is not None:
                rerank_status = f"failed:{reason}"
                merged = [(cid, None) for cid, _ in merged]
            stages.append(
                StageTrace(
                    stage="rerank",
                    status="ok" if reason is None else "failed",
                    reason=reason,
                    ms=_ms(t),
                    items=[_item(cid, i, score) for i, (cid, score) in enumerate(merged)],
                )
            )
        else:
            stages.append(_stage("rerank", merged, t, skipped=True))

        rerank_ms = stages[-1].ms or 0.0

        t = time.perf_counter()
        if config.use_dedup:
            kept = {c.chunk_id for c in dedup([chunks[cid] for cid, _ in merged])}
            deduped = [(cid, score) for cid, score in merged if cid in kept]
        else:
            deduped = merged
        stages.append(_stage("dedup", deduped, t, skipped=not config.use_dedup))
        dedup_ms = stages[-1].ms or 0.0

        t = time.perf_counter()
        top = deduped[: config.final_context_chunks]
        stages.append(_stage("final", top, t))

        t = time.perf_counter()
        fitting = apply_budget([chunks[cid] for cid, _ in top], config.context_token_budget)
        final = top[: len(fitting)]  # a prefix: whole chunks dropped from the bottom
        stages.append(_stage("budget", final, t))
        budget_ms = stages[-1].ms or 0.0

        total_ms = _ms(start)
        trace = RetrievalTrace(
            embed_ms=(embedded - start) * 1000,
            search_ms=(searched - embedded) * 1000,
            total_ms=total_ms,
            stages=stages,
        )
        # Counts and timings only: never the question, chunk text or ids.
        logger.info(
            "retrieval mode=%s embed_ms=%.0f search_ms=%.0f dense=%d keyword=%d fused=%d "
            "rerank=%s rerank_ms=%.0f dedup_dropped=%d dedup_ms=%.1f budget_dropped=%d "
            "budget_ms=%.1f final=%d total_ms=%.0f",
            mode,
            trace.embed_ms,
            trace.search_ms,
            len(dense),
            len(keyword),
            len(merged),
            rerank_status,
            rerank_ms,
            len(merged) - len(deduped),
            dedup_ms,
            len(top) - len(final),
            budget_ms,
            len(final),
            total_ms,
        )
        return RetrievalResult(
            chunks=[chunks[chunk_id] for chunk_id, _ in final],
            trace=trace,
            candidates=list(chunks.values()),
        )


def _item(
    chunk_id: UUID, index: int, score: float | None, matched_terms: int | None = None
) -> TraceItem:
    return TraceItem(chunk_id=chunk_id, rank=index + 1, score=score, matched_terms=matched_terms)


def _stage(
    name: Literal["fusion", "rerank", "dedup", "final", "budget"],
    ranked: list[tuple[UUID, float | None]],
    started: float,
    *,
    skipped: bool = False,
) -> StageTrace:
    return StageTrace(
        stage=name,
        status="skipped" if skipped else "ok",
        ms=_ms(started),
        items=[_item(chunk_id, i, score) for i, (chunk_id, score) in enumerate(ranked)],
    )


def _ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000
