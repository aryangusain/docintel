"""Index a small document, then dense retrieval against the Supabase test project.

Same requirements as test_indexing_flow.py. Removes every row and object it creates.
"""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

from app.core.config import RetrievalConfig, Settings
from app.core.documents import DocumentRecord
from app.db.documents import (
    DENSE_SEARCH,
    ITERATIVE_SCAN,
    PostgresDocumentRepository,
    vector_literal,
)
from app.embedding.fastembed import FastEmbedEmbedder
from app.ingestion.pipeline import index_document
from app.ingestion.upload import register_upload
from app.retrieval.dense import DenseRetriever
from app.storage.supabase import SupabaseStorage

pytestmark = pytest.mark.integration

ANSWER = "The Zephyr pump is serviced every 37 days by replacing its ceramic impeller."
FILLER = "Quarterly budgets are reviewed by the finance committee in the main office. "


@pytest.fixture
def embedder(settings: Settings) -> FastEmbedEmbedder:
    return FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size)


@pytest.fixture
def document(
    settings: Settings,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> Iterator[DocumentRecord]:
    data = f"Run {uuid4()}\n\n{FILLER * 60}\n\n{ANSWER}\n\n{FILLER * 60}\n".encode()
    record = register_upload(
        user_id=user_id,
        raw_filename="pump-manual.txt",
        data=data,
        settings=settings,
        repository=repo,
        storage=storage,
    )
    try:
        index_document(
            record.id, repository=repo, storage=storage, embedder=embedder, settings=settings
        )
        indexed = repo.get_for_user(user_id, record.id)
        assert indexed is not None and indexed.status == "ready"
        yield indexed
    finally:  # both idempotent
        storage.delete(record.storage_path)
        repo.delete(user_id, record.id)


def test_question_finds_the_right_chunk(
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    document: DocumentRecord,
    user_id: UUID,
) -> None:
    retriever = DenseRetriever(embedder, repo)
    question = "How often is the Zephyr pump serviced?"

    results = retriever.retrieve(user_id, question, RetrievalConfig(), [document.id])
    assert 0 < len(results) <= 5
    assert all(r.document_id == document.id for r in results)
    best = results[0]
    assert "Zephyr" in best.text
    assert best.filename == "pump-manual.txt"
    assert best.char_end - best.char_start == len(best.text)
    assert [r.distance for r in results] == sorted(r.distance for r in results)

    # Without a document filter, the user's own document still ranks.
    assert document.id in {
        r.document_id for r in retriever.retrieve(user_id, question, RetrievalConfig(), None)
    }


def test_another_user_gets_nothing(
    repo: PostgresDocumentRepository, embedder: FastEmbedEmbedder, document: DocumentRecord
) -> None:
    other_user = uuid4()
    vector = embedder.embed_query("How often is the Zephyr pump serviced?")
    assert repo.dense_search(other_user, vector, 20, [document.id]) == []
    assert repo.dense_search(other_user, vector, 20, None) == []


def test_iterative_scan_timeout_and_explain(
    settings: Settings,
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> None:
    params = {
        "embedding": vector_literal(embedder.embed_query("pump")),
        "user_id": user_id,
        "document_ids": None,
        "limit": 20,
    }
    with repo._transaction() as conn:
        version = conn.execute(
            "select extversion from pg_extension where extname = 'vector'"
        ).fetchone()
        assert version is not None
        # Iterative scans need pgvector >= 0.8.0; older versions would accept the setting
        # as an unknown placeholder and silently ignore it.
        assert tuple(int(p) for p in version[0].split(".")[:2]) >= (0, 8)

        conn.execute(ITERATIVE_SCAN)
        scan = conn.execute("select current_setting('hnsw.iterative_scan')").fetchone()
        timeout = conn.execute(
            "select setting from pg_settings where name = 'statement_timeout'"
        ).fetchone()
        plan = conn.execute("explain " + DENSE_SEARCH, params).fetchall()

    assert scan == ("strict_order",)
    assert timeout is not None and int(timeout[0]) == round(settings.db_timeout_seconds * 1000)
    # A tiny test table may be seq-scanned; this only proves the query plans and runs.
    assert plan
    print("\n".join(row[0] for row in plan))
