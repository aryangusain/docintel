import uuid
from uuid import UUID

from app.core.config import RetrievalConfig
from app.core.retrieval import RetrievedChunk
from app.retrieval.dense import DenseRetriever

USER = uuid.uuid4()


def chunk(i: int) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="a.txt",
        page_number=None,
        section=None,
        char_start=i * 10,
        char_end=i * 10 + 5,
        text=f"chunk {i}",
        distance=i / 100,
    )


class FakeEmbedder:
    def __init__(self) -> None:
        self.queries: list[str] = []

    def embed_query(self, text: str) -> list[float]:
        self.queries.append(text)
        return [0.25] * 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise AssertionError("questions must use embed_query")


class FakeSearch:
    def __init__(self, rows: list[RetrievedChunk]) -> None:
        self.rows = rows
        self.calls: list[tuple[UUID, list[float], int, list[UUID] | None]] = []

    def dense_search(
        self, user_id: UUID, embedding: list[float], limit: int, document_ids: list[UUID] | None
    ) -> list[RetrievedChunk]:
        self.calls.append((user_id, embedding, limit, document_ids))
        return self.rows[:limit]


def test_counts_come_from_config_and_ids_are_passed_through() -> None:
    rows = [chunk(i) for i in range(30)]
    embedder, search = FakeEmbedder(), FakeSearch(rows)
    config = RetrievalConfig(dense_candidates=12, rerank_candidates=8, final_context_chunks=3)
    doc_ids = [uuid.uuid4()]

    result = DenseRetriever(embedder, search).retrieve(USER, "what is x?", config, doc_ids)

    assert result == rows[:3]
    ((user_id, embedding, limit, passed_ids),) = search.calls
    assert (user_id, limit, passed_ids) == (USER, 12, doc_ids)
    assert embedding == [0.25] * 384
    assert embedder.queries == ["what is x?"]


def test_defaults_and_no_document_filter() -> None:
    search = FakeSearch([chunk(i) for i in range(30)])
    result = DenseRetriever(FakeEmbedder(), search).retrieve(USER, "q", RetrievalConfig(), None)
    assert len(result) == 5
    assert search.calls[0][2:] == (20, None)


def test_no_matches_is_empty() -> None:
    assert (
        DenseRetriever(FakeEmbedder(), FakeSearch([])).retrieve(USER, "q", RetrievalConfig(), None)
        == []
    )
