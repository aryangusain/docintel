"""Evaluation records and the repository interface. Implemented in ``app.db.eval_runs``."""

from datetime import datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.documents import DocumentStatus


class CorpusDocument(BaseModel):
    """One of the eval account's documents, any status (the CLI rejects non-ready ones)."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    filename: str
    content_hash: str
    status: DocumentStatus


class CorpusChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: UUID
    document_id: UUID
    chunk_index: int
    page_number: int | None
    section: str | None
    char_start: int
    char_end: int
    text: str


class NewEvalRun(BaseModel):
    """One CLI run. A failed run carries an error_message and no metrics or per-query rows."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["completed", "failed"]
    kind: Literal["retrieval", "answer"]
    strategy: str
    environment: Literal["local", "ec2"]
    question_count: int
    dataset_version: str
    git_sha: str | None
    llm_model: str | None = None
    config: dict[str, Any]
    metrics: dict[str, Any] = {}
    per_query: list[dict[str, Any]] | None = None
    error_message: str | None = None


class EvalRunSummary(BaseModel):
    """A completed run as the dashboard's run picker lists it."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    kind: Literal["retrieval", "answer"]
    environment: Literal["local", "ec2"]
    question_count: int
    created_at: datetime
    git_sha: str | None
    llm_model: str | None


class EvalRun(EvalRunSummary):
    """A completed run in full, as saved by the eval CLI (metrics are read, never recomputed)."""

    strategy: str
    dataset_version: str
    finished_at: datetime | None
    config: dict[str, Any]
    metrics: dict[str, Any]
    per_query: list[dict[str, Any]] | None


class EvalRepository(Protocol):
    def corpus_documents(self, user_id: UUID) -> list[CorpusDocument]:
        """All of the user's documents, any status (user_id filtered in SQL)."""
        ...

    def corpus_chunks(self, user_id: UUID) -> list[CorpusChunk]:
        """Chunks of the user's 'ready' documents only."""
        ...

    def has_eval_columns(self) -> bool:
        """True once 003_eval_runs.sql has been applied."""
        ...

    def save_run(self, run: NewEvalRun) -> UUID: ...

    def get_run(self, run_id: UUID) -> dict[str, Any] | None:
        """Any status (the CLI and tests). The API uses the completed-only reads below."""
        ...

    def list_completed_runs(self, kind: str, limit: int) -> list[EvalRunSummary]:
        """Completed runs of ``kind``, newest first (status filtered in SQL)."""
        ...

    def get_completed_run(self, run_id: UUID) -> EvalRun | None:
        """The run if it exists and is completed (status filtered in SQL), else None."""
        ...
