"""A saved retrieval run's metrics and per-query rows (saved, then read by the dashboard)."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class MetricRow(BaseModel):
    """Macro means over ``n`` questions."""

    model_config = ConfigDict(frozen=True)

    n: int
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    precision_at_1: float
    precision_at_3: float
    precision_at_5: float
    mrr: float


class AblationMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    overall: MetricRow
    by_category: dict[str, MetricRow]


class RankedChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: UUID
    filename: str
    page_number: int | None
    section: str | None
    chunk_index: int | None


class QueryResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    category: str
    ablation: str
    chunks: list[RankedChunk]  # final context, best first
    relevant_ranks: list[int]  # 1-based ranks of relevant chunks
    covered_items: dict[str, list[int]]  # "k" -> indexes of the evidence items covered at k
    evidence_items: int
    retrieval_ms: float
    rerank_attempts: int  # 1 = no retry
