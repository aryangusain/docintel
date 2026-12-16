"""Retrieval records and interfaces shared by retrieval/, generation/ and api/.

Implementations live in ``app.retrieval`` and ``app.db``; only ``app.main`` wires them in.
"""

from collections.abc import Sequence
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.config import RetrievalConfig
from app.core.documents import FileType


class RetrievedChunk(BaseModel):
    """One chunk with the metadata citations are built from. Always the caller's own."""

    model_config = ConfigDict(frozen=True)

    chunk_id: UUID
    document_id: UUID
    filename: str
    page_number: int | None
    section: str | None
    char_start: int
    char_end: int
    text: str
    token_count: int  # embedding-model tokens, special tokens excluded


class ScoredChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk: RetrievedChunk
    score: float  # raw SQL value: cosine distance (dense, lower is closer) or ts_rank_cd (keyword)
    matched_terms: int | None = None  # keyword only: distinct question lexemes in the chunk


class SearchResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    dense: list[ScoredChunk]
    keyword: list[ScoredChunk]


class RetrievalFilters(BaseModel):
    """Narrow the search. Never widens it: user_id and the 'ready' status are not filters."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_ids: list[UUID] | None = None  # ids the user does not own match nothing
    file_types: list[FileType] | None = None


class ChunkSearch(Protocol):
    def search(
        self,
        user_id: UUID,
        embedding: list[float],
        question: str,
        filters: RetrievalFilters,
        dense_limit: int,
        keyword_limit: int,
    ) -> SearchResult:
        """The top dense and keyword matches among the user's 'ready' documents.

        ``keyword_limit=0`` turns keyword search off. Row order is not guaranteed: callers sort.
        Raises RepositoryUnavailableError.
        """
        ...


class Reranker(Protocol):
    def score(self, query: str, texts: list[str]) -> list[float]:
        """One relevance logit per text, in order (may be negative; higher is better).

        Blocking: run in a thread. Raises RerankerBusyError, RerankerLoadError, or any other
        exception on failure; callers fall back to the previous order.
        """
        ...


class TraceItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: UUID
    rank: int  # from 1
    score: float | None  # higher is better in every stage; None where the stage has no score
    matched_terms: int | None = None


class StageTrace(BaseModel):
    model_config = ConfigDict(frozen=True)

    stage: Literal["dense", "keyword", "fusion", "rerank", "dedup", "final", "budget"]
    status: Literal["ok", "skipped", "failed"]
    ms: float | None  # None: timed together in RetrievalTrace.search_ms (one SQL statement)
    items: list[TraceItem]
    reason: Literal["busy", "load_failed", "error"] | None = None  # why a stage failed


class RetrievalTrace(BaseModel):
    """For the Phase 4 playground. Never sent from /api/query, never logged (ids only)."""

    model_config = ConfigDict(frozen=True)

    embed_ms: float
    search_ms: float
    total_ms: float
    stages: list[StageTrace]

    def top_rerank_score(self) -> float | None:
        """The best cross-encoder logit, or None if reranking was skipped, failed or had no input.

        Abstention layer 1 compares it with ``abstain_score_threshold``; None skips that layer.
        """
        stage = next((s for s in self.stages if s.stage == "rerank"), None)
        if stage is None or stage.status != "ok" or not stage.items:
            return None
        return stage.items[0].score


class RetrievalResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunks: list[RetrievedChunk]
    trace: RetrievalTrace
    # Every dense and keyword match the trace names, for the playground. /api/query ignores it.
    candidates: list[RetrievedChunk] = []


def refuses_before_llm(
    chunks: Sequence[RetrievedChunk], top_score: float | None, threshold: float
) -> bool:
    """Abstention layer 1: no chunks, or a top reranker logit below ``threshold``.

    ``top_score`` is None when reranking was skipped or failed: there is no logit, so only
    "no chunks" counts then. answer_events, the evaluation and the playground all use this rule.
    """
    return not chunks or (top_score is not None and top_score < threshold)


class Retriever(Protocol):
    def retrieve(
        self,
        user_id: UUID,
        question: str,
        config: RetrievalConfig,
        filters: RetrievalFilters,
    ) -> RetrievalResult:
        """The final context chunks for ``question``, best first (blocking: run in a thread)."""
        ...
