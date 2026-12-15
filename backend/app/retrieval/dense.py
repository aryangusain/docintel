"""Dense (vector) retrieval: embed the question, take the nearest chunks."""

from uuid import UUID

from app.core.config import RetrievalConfig
from app.core.embedding import Embedder
from app.core.retrieval import ChunkSearch, RetrievedChunk


class DenseRetriever:
    def __init__(self, embedder: Embedder, search: ChunkSearch) -> None:
        self._embedder = embedder
        self._search = search

    def retrieve(
        self,
        user_id: UUID,
        question: str,
        config: RetrievalConfig,
        document_ids: list[UUID] | None,
    ) -> list[RetrievedChunk]:
        candidates = self._search.dense_search(
            user_id, self._embedder.embed_query(question), config.dense_candidates, document_ids
        )
        # No reranking yet (Phase 2): the closest candidates are the context.
        return candidates[: config.final_context_chunks]
