"""Retrieval records and interfaces shared by retrieval/, generation/ and api/.

Implementations live in ``app.retrieval`` and ``app.db``; only ``app.main`` wires them in.
"""

from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.config import RetrievalConfig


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
    distance: float  # cosine distance, lower is closer


class ChunkSearch(Protocol):
    def dense_search(
        self,
        user_id: UUID,
        embedding: list[float],
        limit: int,
        document_ids: list[UUID] | None,
    ) -> list[RetrievedChunk]:
        """Nearest chunks of the user's 'ready' documents, closest first.

        ``document_ids`` narrows the search; ids the user does not own match nothing.
        Raises RepositoryUnavailableError.
        """
        ...


class Retriever(Protocol):
    def retrieve(
        self,
        user_id: UUID,
        question: str,
        config: RetrievalConfig,
        document_ids: list[UUID] | None,
    ) -> list[RetrievedChunk]:
        """The final context chunks for ``question``, best first (blocking: run in a thread)."""
        ...
