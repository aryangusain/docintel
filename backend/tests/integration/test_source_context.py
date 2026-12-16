"""The chunk-context query against the real schema (``pytest -m integration``)."""

from uuid import UUID, uuid4

import pytest

from app.api.sources import split_context
from app.core.documents import DocumentRecord
from app.db.documents import PostgresDocumentRepository

pytestmark = pytest.mark.integration


def test_context_has_the_neighbors_and_only_for_the_owner(
    repo: PostgresDocumentRepository, document: DocumentRecord, user_id: UUID
) -> None:
    with repo._transaction() as conn:  # the test reads chunk ids directly
        ids = [
            r[0]
            for r in conn.execute(
                "select id from public.chunks where document_id = %s order by chunk_index",
                (document.id,),
            ).fetchall()
        ]
    assert len(ids) >= 3
    rows = repo.chunk_context(user_id, document.id, ids[1])
    assert [r.chunk_id for r in rows] == ids[:3]
    assert split_context(rows, ids[1]) is not None

    assert repo.chunk_context(uuid4(), document.id, ids[1]) == []  # another user
    assert repo.chunk_context(user_id, uuid4(), ids[1]) == []  # wrong document
    assert repo.chunk_context(user_id, document.id, uuid4()) == []  # unknown chunk
