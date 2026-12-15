"""Postgres implementation of DocumentRepository (psycopg 3, raw SQL, no ORM).

Every query filters by user_id inside the SQL (rule 2). The backend connects as a
role that bypasses RLS, so these filters are the primary access control.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row
from psycopg_pool import ConnectionPool

from app.core.config import Settings
from app.core.documents import DocumentRecord, InsertResult, NewDocument
from app.core.errors import (
    DocumentLimitError,
    DuplicateDocumentError,
    RepositoryUnavailableError,
)
from app.core.retry import call_with_retries

# OperationalError covers connection loss, QueryCanceled (statement_timeout) and
# psycopg_pool's PoolTimeout / PoolClosed.
_UNAVAILABLE = (psycopg.OperationalError,)

_INSERT = """
insert into public.documents
  (id, user_id, filename, mime_type, size_bytes, page_count, storage_path, content_hash, status)
values
  (%(id)s, %(user_id)s, %(filename)s, %(mime_type)s, %(size_bytes)s, %(page_count)s,
   %(storage_path)s, %(content_hash)s, 'pending')
returning id, user_id, filename, mime_type, size_bytes, page_count, storage_path,
          content_hash, status, error_message, created_at, updated_at
"""

_LIST = """
select id, user_id, filename, mime_type, size_bytes, page_count, storage_path,
       content_hash, status, error_message, created_at, updated_at
from public.documents
where user_id = %s
order by created_at desc
"""

_GET = """
select id, user_id, filename, mime_type, size_bytes, page_count, storage_path,
       content_hash, status, error_message, created_at, updated_at
from public.documents
where id = %s and user_id = %s
"""


def create_pool(settings: Settings) -> ConnectionPool:
    """Open a pool without waiting: a DB outage at startup must not block the app."""
    timeout = settings.db_timeout_seconds
    return ConnectionPool(
        settings.database_url.get_secret_value(),
        min_size=1,
        max_size=10,
        timeout=timeout,  # wait for a free connection
        kwargs={
            "connect_timeout": max(1, round(timeout)),
            # Supabase's transaction pooler does not support prepared statements.
            "prepare_threshold": None,
        },
        check=ConnectionPool.check_connection,
        name="docintel",
        open=True,
    )


class PostgresDocumentRepository:
    def __init__(self, pool: ConnectionPool, settings: Settings) -> None:
        self._pool = pool
        self._timeout_ms = str(round(settings.db_timeout_seconds * 1000))
        self._retries = settings.external_max_retries

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Connection]:
        with self._pool.connection() as conn, conn.transaction():
            # Per-transaction (is_local=true): startup options may not survive the pooler.
            conn.execute("select set_config('statement_timeout', %s, true)", (self._timeout_ms,))
            yield conn

    def insert_pending(self, doc: NewDocument, max_docs: int) -> InsertResult:
        # Not retried: if the commit succeeded but the reply was lost, a retry would
        # report this upload as its own duplicate.
        try:
            return self._insert_pending(doc, max_docs)
        except UniqueViolation as exc:
            # Only reachable if a writer bypassed the advisory lock below.
            existing_id = self._find_by_hash(doc.user_id, doc.content_hash)
            if existing_id is None:
                raise RepositoryUnavailableError("unique violation without a row") from exc
            raise DuplicateDocumentError(existing_id) from exc
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"insert failed: {type(exc).__name__}") from exc

    def _insert_pending(self, doc: NewDocument, max_docs: int) -> InsertResult:
        with self._transaction() as conn:
            # Serializes this user's uploads until commit, so the limit and duplicate
            # checks below cannot race. Transaction-scoped: safe behind the pooler.
            conn.execute(
                "select pg_advisory_xact_lock(hashtextextended(%s::text, 0))", (doc.user_id,)
            )
            existing = conn.execute(
                "select id, status from public.documents where user_id = %s and content_hash = %s",
                (doc.user_id, doc.content_hash),
            ).fetchone()
            replaced_path: str | None = None
            if existing is not None:
                existing_id, status = existing
                if status != "failed":
                    raise DuplicateDocumentError(existing_id)
                deleted = conn.execute(
                    "delete from public.documents where id = %s and user_id = %s "
                    "returning storage_path",
                    (existing_id, doc.user_id),
                ).fetchone()
                replaced_path = deleted[0] if deleted else None

            count_row = conn.execute(
                "select count(*) from public.documents where user_id = %s", (doc.user_id,)
            ).fetchone()
            if count_row is not None and count_row[0] >= max_docs:
                raise DocumentLimitError("Document limit reached.")

            # Known gap: a crash, or a commit whose reply is lost, before the storage
            # upload leaves a 'pending' row with no file, and re-uploading it returns 409.
            # Accepted for now; the DELETE endpoint is the way to recover.
            cur = conn.cursor(row_factory=class_row(DocumentRecord))
            record = cur.execute(_INSERT, doc.model_dump()).fetchone()
            if record is None:
                raise RepositoryUnavailableError("insert returned no row")
            return InsertResult(record=record, replaced_storage_path=replaced_path)

    def _find_by_hash(self, user_id: UUID, content_hash: str) -> UUID | None:
        def run() -> UUID | None:
            with self._transaction() as conn:
                row = conn.execute(
                    "select id from public.documents where user_id = %s and content_hash = %s",
                    (user_id, content_hash),
                ).fetchone()
                return row[0] if row else None

        return self._with_retries(run)

    def list_for_user(self, user_id: UUID) -> list[DocumentRecord]:
        def run() -> list[DocumentRecord]:
            with self._transaction() as conn:
                cur = conn.cursor(row_factory=class_row(DocumentRecord))
                return cur.execute(_LIST, (user_id,)).fetchall()

        return self._with_retries(run)

    def get_for_user(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None:
        def run() -> DocumentRecord | None:
            with self._transaction() as conn:
                cur = conn.cursor(row_factory=class_row(DocumentRecord))
                return cur.execute(_GET, (document_id, user_id)).fetchone()

        return self._with_retries(run)

    def delete(self, user_id: UUID, document_id: UUID) -> None:
        def run() -> None:
            with self._transaction() as conn:
                conn.execute(
                    "delete from public.documents where id = %s and user_id = %s",
                    (document_id, user_id),
                )

        self._with_retries(run)

    def _with_retries[T](self, fn: Callable[[], T]) -> T:
        try:
            return call_with_retries(fn, retries=self._retries, retry_on=_UNAVAILABLE)
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"query failed: {type(exc).__name__}") from exc
