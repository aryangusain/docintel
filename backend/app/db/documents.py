"""Postgres implementation of DocumentRepository (psycopg 3, raw SQL, no ORM).

Every user-facing query filters by user_id inside the SQL (rule 2). The backend connects
as a role that bypasses RLS, so these filters are the primary access control. The indexing
methods are keyed by a document id the backend itself queued; chunks take their user_id from
the locked document row, never from a caller.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from uuid import UUID

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import class_row, dict_row
from psycopg_pool import ConnectionPool

from app.core.config import Settings
from app.core.documents import (
    MIME_TYPES,
    ContextChunk,
    DocumentRecord,
    InsertResult,
    NewChunk,
    NewDocument,
)
from app.core.errors import (
    DocumentLimitError,
    DuplicateDocumentError,
    RepositoryUnavailableError,
)
from app.core.retrieval import RetrievalFilters, RetrievedChunk, ScoredChunk, SearchResult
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

_CLAIM = """
update public.documents
set status = 'indexing', error_message = null
where id = %s and status = 'pending'
returning id, user_id, filename, mime_type, size_bytes, page_count, storage_path,
          content_hash, status, error_message, created_at, updated_at
"""

# Schema-qualified cast: the vector type lives in the extensions schema, which may not be on
# the pooler's search_path. The column's vector(384) typmod enforces the dimension.
_INSERT_CHUNK = """
insert into public.chunks
  (document_id, user_id, chunk_index, page_number, section, char_start, char_end, text,
   token_count, embedding)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::extensions.vector)
"""

# Both GUCs in one round trip, transaction-local (is_local=true): startup options may not survive
# the pooler. Iterative scan: with the user/status filter applied after the HNSW scan, a plain
# scan can return fewer than ``limit`` rows; strict_order keeps the results sorted by distance.
_SETTINGS = "select set_config('statement_timeout', %s, true)"
_SETTINGS_WITH_SCAN = _SETTINGS + ", set_config('hnsw.iterative_scan', 'strict_order', true)"

# Dense and keyword search in ONE statement. Raw string: the backslashes must reach Postgres.
#
# Keyword: ANY question term, not all (websearch_to_tsquery ANDs them, so full questions match
# nothing). The OR query is built from the question's own lexemes, each quoted (quotes and
# backslashes doubled) and cast with ::tsquery, which does not normalize again; to_tsquery would
# stem the stems. Same 'english' config as chunks.tsv in 001_init.sql. No lexemes (empty,
# stopwords, emoji, operators only) means no keyword rows. Ranked by distinct question lexemes
# matched first: ts_rank_cd alone lets a chunk repeating one common word beat the exact code.
#
# Dense: no tiebreak column, which would stop the HNSW index from serving the sort. Operator and
# cast are schema-qualified: extensions may not be on the pooler's search_path.
#
# UNION ALL keeps neither half's order: the caller sorts each list with the same keys.
HYBRID_SEARCH = r"""
with q as (
  select coalesce(array_agg(t.lexeme), '{}'::text[]) as lexemes,
         string_agg('''' || replace(replace(t.lexeme, '\', '\\'), '''', '''''') || '''', ' | ')
           ::tsquery as query
  from unnest(to_tsvector('english'::regconfig, %(question)s::text)) as t
)
(
  select 'dense'::text as source, c.id as chunk_id, c.document_id, d.filename, c.page_number,
         c.section, c.char_start, c.char_end, c.text, c.token_count,
         c.embedding operator(extensions.<=>) %(embedding)s::extensions.vector as score,
         null::integer as matched_terms
  from public.chunks c
  join public.documents d on d.id = c.document_id and d.user_id = c.user_id
  where c.user_id = %(user_id)s
    and d.status = 'ready'
    and (%(document_ids)s::uuid[] is null or c.document_id = any(%(document_ids)s::uuid[]))
    and (%(mime_types)s::text[] is null or d.mime_type = any(%(mime_types)s::text[]))
  order by score
  limit %(dense_limit)s
)
union all
(
  select 'keyword'::text as source, c.id as chunk_id, c.document_id, d.filename, c.page_number,
         c.section, c.char_start, c.char_end, c.text, c.token_count,
         ts_rank_cd(c.tsv, q.query)::float8 as score,
         (select count(*) from unnest(q.lexemes) l where l = any(tsvector_to_array(c.tsv)))::integer
           as matched_terms
  from q
  cross join public.chunks c
  join public.documents d on d.id = c.document_id and d.user_id = c.user_id
  where cardinality(q.lexemes) > 0
    and c.tsv @@ q.query
    and c.user_id = %(user_id)s
    and d.status = 'ready'
    and (%(document_ids)s::uuid[] is null or c.document_id = any(%(document_ids)s::uuid[]))
    and (%(mime_types)s::text[] is null or d.mime_type = any(%(mime_types)s::text[]))
  order by matched_terms desc, score desc, chunk_id
  limit %(keyword_limit)s
)
"""

# The cited chunk and its neighbors by chunk_index. user_id is checked on the chunk and on its
# document, which must be 'ready'; another user's, a deleted or an unknown chunk gives no rows.
# Served by chunks_document_index_key (document_id, chunk_index).
_CHUNK_CONTEXT = """
with cited as (
  select c.document_id, c.chunk_index
  from public.chunks c
  join public.documents d on d.id = c.document_id and d.user_id = c.user_id
  where c.id = %(chunk_id)s
    and c.document_id = %(document_id)s
    and c.user_id = %(user_id)s
    and d.status = 'ready'
)
select c.id as chunk_id, c.chunk_index, c.char_start, c.char_end, c.text
from cited
join public.chunks c
  on c.document_id = cited.document_id
 and c.chunk_index between cited.chunk_index - 1 and cited.chunk_index + 1
where c.user_id = %(user_id)s
order by c.chunk_index
"""

# One statement: the conflict branch only increments below the limit, so concurrent requests
# cannot overshoot it. No row back means the quota is used up. current_date is the DB's (UTC).
_CONSUME_QUERY = """
insert into public.usage as u (user_id, usage_date, query_count)
values (%s, current_date, 1)
on conflict (user_id, usage_date) do update set query_count = u.query_count + 1
  where u.query_count < %s
returning u.query_count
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
        self._insert_timeout_ms = str(round(settings.db_insert_timeout_seconds * 1000))
        self._retries = settings.external_max_retries

    @contextmanager
    def _transaction(
        self, timeout_ms: str | None = None, *, iterative_scan: bool = False
    ) -> Iterator[psycopg.Connection]:
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(
                _SETTINGS_WITH_SCAN if iterative_scan else _SETTINGS,
                (timeout_ms or self._timeout_ms,),
            )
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

    def chunk_context(self, user_id: UUID, document_id: UUID, chunk_id: UUID) -> list[ContextChunk]:
        params = {"user_id": user_id, "document_id": document_id, "chunk_id": chunk_id}

        def run() -> list[ContextChunk]:
            with self._transaction() as conn:
                cur = conn.cursor(row_factory=class_row(ContextChunk))
                return cur.execute(_CHUNK_CONTEXT, params).fetchall()

        return self._with_retries(run)

    def claim_pending(self, document_id: UUID) -> DocumentRecord | None:
        # Not retried: if the claim committed but the reply was lost, a retry would find the
        # row 'indexing' and skip it. The caller marks the row failed instead.
        try:
            with self._transaction() as conn:
                cur = conn.cursor(row_factory=class_row(DocumentRecord))
                return cur.execute(_CLAIM, (document_id,)).fetchone()
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"claim failed: {type(exc).__name__}") from exc

    def save_chunks(self, document_id: UUID, title: str | None, chunks: list[NewChunk]) -> bool:
        def run() -> bool:
            with self._transaction(self._insert_timeout_ms) as conn:
                # Lock first: a concurrent DELETE waits for this commit (then cascades to the
                # chunks), or has already removed the row and nothing is written.
                row = conn.execute(
                    "select user_id, status from public.documents where id = %s for update",
                    (document_id,),
                ).fetchone()
                if row is None:
                    return False
                user_id, status = row
                if status == "ready":
                    return True  # an earlier attempt committed; only its reply was lost
                if status != "indexing":
                    return False
                with conn.cursor() as cur:
                    cur.executemany(
                        _INSERT_CHUNK,
                        [
                            (
                                document_id,
                                user_id,
                                c.chunk_index,
                                c.page_number,
                                c.section,
                                c.char_start,
                                c.char_end,
                                c.text,
                                c.token_count,
                                vector_literal(c.embedding),
                            )
                            for c in chunks
                        ],
                    )
                conn.execute(
                    "update public.documents set status = 'ready', error_message = null, "
                    "title = %s where id = %s",
                    (title, document_id),
                )
                return True

        # Safe to retry: the status check above turns a replay into a no-op.
        return self._with_retries(run)

    def mark_failed(self, document_id: UUID, message: str) -> None:
        def run() -> None:
            with self._transaction() as conn:
                conn.execute(
                    "update public.documents set status = 'failed', error_message = %s "
                    "where id = %s and status in ('pending', 'indexing')",
                    (message, document_id),
                )

        self._with_retries(run)

    def fail_interrupted(self, message: str) -> int:
        def run() -> int:
            with self._transaction() as conn:
                cur = conn.execute(
                    "update public.documents set status = 'failed', error_message = %s "
                    "where status in ('pending', 'indexing')",
                    (message,),
                )
                return cur.rowcount

        return self._with_retries(run)

    def search(
        self,
        user_id: UUID,
        embedding: list[float],
        question: str,
        filters: RetrievalFilters,
        dense_limit: int,
        keyword_limit: int,
    ) -> SearchResult:
        params = search_params(user_id, embedding, question, filters, dense_limit, keyword_limit)

        # Round trips: BEGIN, both settings, this one statement, COMMIT.
        def run() -> SearchResult:
            with self._transaction(iterative_scan=True) as conn:
                cur = conn.cursor(row_factory=dict_row)
                rows = cur.execute(HYBRID_SEARCH, params).fetchall()
            dense: list[ScoredChunk] = []
            keyword: list[ScoredChunk] = []
            for row in rows:
                source = row.pop("source")
                scored = ScoredChunk(
                    chunk=RetrievedChunk.model_validate(row),
                    score=row["score"],
                    matched_terms=row["matched_terms"],
                )
                (dense if source == "dense" else keyword).append(scored)
            return SearchResult(dense=dense, keyword=keyword)

        return self._with_retries(run)

    def consume_query(self, user_id: UUID, limit: int) -> bool:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        # Not retried: if the commit succeeded but the reply was lost, a retry would count twice.
        try:
            with self._transaction() as conn:
                return conn.execute(_CONSUME_QUERY, (user_id, limit)).fetchone() is not None
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"quota failed: {type(exc).__name__}") from exc

    def _with_retries[T](self, fn: Callable[[], T]) -> T:
        try:
            return call_with_retries(fn, retries=self._retries, retry_on=_UNAVAILABLE)
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"query failed: {type(exc).__name__}") from exc


def search_params(
    user_id: UUID,
    embedding: list[float],
    question: str,
    filters: RetrievalFilters,
    dense_limit: int,
    keyword_limit: int,
) -> dict[str, object]:
    """Bound parameters of HYBRID_SEARCH. The question is never put into the SQL text."""
    if dense_limit < 1 or keyword_limit < 0:
        raise ValueError("dense_limit must be >= 1 and keyword_limit >= 0")
    return {
        "question": question,
        "embedding": vector_literal(embedding),
        "user_id": user_id,  # always the token's user (rule 2)
        "document_ids": filters.document_ids,
        "mime_types": (
            None if filters.file_types is None else [MIME_TYPES[t] for t in filters.file_types]
        ),
        "dense_limit": dense_limit,
        "keyword_limit": keyword_limit,
    }


def vector_literal(values: Sequence[float]) -> str:
    """pgvector text input, e.g. ``[0.1,-0.2]``."""
    return "[" + ",".join(repr(float(v)) for v in values) + "]"
