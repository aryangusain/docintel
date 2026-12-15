"""Upload -> index -> ready -> chunks -> delete -> chunks gone, against the Supabase test project.

Same requirements as test_upload_flow.py, plus migration 001 applied. Downloads the FastEmbed
model on first run. Removes every row and object it creates.
"""

from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.db.documents import PostgresDocumentRepository
from app.embedding.fastembed import FastEmbedEmbedder
from app.ingestion.delete import delete_document
from app.ingestion.pipeline import index_document
from app.ingestion.upload import register_upload
from app.storage.supabase import SupabaseStorage

pytestmark = pytest.mark.integration


def chunk_rows(repo: PostgresDocumentRepository, document_id: UUID) -> list[tuple]:
    with repo._transaction() as conn:
        return conn.execute(
            "select user_id, chunk_index, char_start, char_end, text, "
            "extensions.vector_dims(embedding) from public.chunks "
            "where document_id = %s order by chunk_index",
            (document_id,),
        ).fetchall()


def test_upload_index_ready_then_delete_removes_chunks(
    settings: Settings,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
    user_id: UUID,
) -> None:
    paragraph = "DocIntel indexes uploaded files into searchable chunks with citations. "
    data = f"Run {uuid4()}\n\n{paragraph * 120}\n".encode()  # unique hash, several chunks
    record = None
    try:
        record = register_upload(
            user_id=user_id,
            raw_filename="indexing.txt",
            data=data,
            settings=settings,
            repository=repo,
            storage=storage,
        )
        index_document(
            record.id,
            repository=repo,
            storage=storage,
            embedder=FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size),
            settings=settings,
        )

        indexed = repo.get_for_user(user_id, record.id)
        assert indexed is not None
        assert (indexed.status, indexed.error_message) == ("ready", None)
        rows = chunk_rows(repo, record.id)
        assert len(rows) > 1
        assert [r[1] for r in rows] == list(range(len(rows)))
        assert all(r[0] == user_id and r[5] == 384 for r in rows)
        assert rows[0][4].startswith("Run ")
        assert all(r[3] - r[2] == len(r[4]) for r in rows)

        # A save retried after a lost commit reply sees 'ready': success, nothing written.
        assert repo.save_chunks(record.id, None, []) is True
        assert len(chunk_rows(repo, record.id)) == len(rows)

        delete_document(user_id=user_id, document_id=record.id, repository=repo, storage=storage)
        assert repo.get_for_user(user_id, record.id) is None
        assert chunk_rows(repo, record.id) == []
    finally:
        if record is not None:  # both idempotent
            storage.delete(record.storage_path)
            repo.delete(user_id, record.id)
