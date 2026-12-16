"""Postgres implementation of EvalRepository.

Corpus queries filter by user_id inside the SQL (rule 2). Runs are written only by the eval
CLI, which connects with the backend's database role.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import class_row, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.core.config import Settings
from app.core.errors import RepositoryUnavailableError
from app.core.evaluation import CorpusChunk, CorpusDocument, EvalRun, EvalRunSummary, NewEvalRun
from app.core.retry import call_with_retries

_UNAVAILABLE = (psycopg.OperationalError,)
_SETTINGS = "select set_config('statement_timeout', %s, true)"
EVAL_COLUMNS = ("kind", "environment", "question_count")  # added by 003_eval_runs.sql

_DOCUMENTS = """
select id, filename, content_hash, status
from public.documents
where user_id = %s
order by filename
"""

_CHUNKS = """
select c.id as chunk_id, c.document_id, c.chunk_index, c.page_number, c.section,
       c.char_start, c.char_end, c.text
from public.chunks c
join public.documents d on d.id = c.document_id and d.user_id = c.user_id
where c.user_id = %s and d.status = 'ready'
order by c.document_id, c.chunk_index
"""

_COLUMNS = """
select count(*) from information_schema.columns
where table_schema = 'public' and table_name = 'eval_runs' and column_name = any(%s)
"""

_INSERT = """
insert into public.eval_runs
  (status, kind, strategy, environment, question_count, dataset_version, git_sha, llm_model,
   config, metrics, per_query, error_message, finished_at)
values
  (%(status)s, %(kind)s, %(strategy)s, %(environment)s, %(question_count)s,
   %(dataset_version)s, %(git_sha)s, %(llm_model)s, %(config)s, %(metrics)s, %(per_query)s,
   %(error_message)s, now())
returning id
"""

# The API reads completed runs only: the status filter is in the SQL (RLS is the second layer).
_LIST_COMPLETED = """
select id, kind, environment, question_count, created_at, git_sha, llm_model
from public.eval_runs
where status = 'completed' and kind = %s
order by created_at desc
limit %s
"""

_GET_COMPLETED = """
select id, kind, environment, question_count, created_at, git_sha, llm_model, strategy,
       dataset_version, finished_at, config, metrics, per_query
from public.eval_runs
where id = %s and status = 'completed'
"""


class PostgresEvalRepository:
    def __init__(self, pool: ConnectionPool, settings: Settings) -> None:
        self._pool = pool
        self._timeout_ms = str(round(settings.db_timeout_seconds * 1000))
        self._retries = settings.external_max_retries

    @contextmanager
    def _transaction(self) -> Iterator[psycopg.Connection]:
        with self._pool.connection() as conn, conn.transaction():
            conn.execute(_SETTINGS, (self._timeout_ms,))
            yield conn

    def corpus_documents(self, user_id: UUID) -> list[CorpusDocument]:
        def run() -> list[CorpusDocument]:
            with (
                self._transaction() as conn,
                conn.cursor(row_factory=class_row(CorpusDocument)) as cur,
            ):
                return cur.execute(_DOCUMENTS, (user_id,)).fetchall()

        return self._with_retries(run)

    def corpus_chunks(self, user_id: UUID) -> list[CorpusChunk]:
        def run() -> list[CorpusChunk]:
            with (
                self._transaction() as conn,
                conn.cursor(row_factory=class_row(CorpusChunk)) as cur,
            ):
                return cur.execute(_CHUNKS, (user_id,)).fetchall()

        return self._with_retries(run)

    def has_eval_columns(self) -> bool:
        def run() -> bool:
            with self._transaction() as conn:
                row = conn.execute(_COLUMNS, (list(EVAL_COLUMNS),)).fetchone()
                return row is not None and row[0] == len(EVAL_COLUMNS)

        return self._with_retries(run)

    def save_run(self, run: NewEvalRun) -> UUID:
        # Not retried: if the commit succeeded but the reply was lost, a retry would save twice.
        params: dict[str, Any] = run.model_dump(mode="json")
        for key in ("config", "metrics", "per_query"):
            params[key] = None if params[key] is None else Jsonb(params[key])
        try:
            with self._transaction() as conn:
                row = conn.execute(_INSERT, params).fetchone()
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"save failed: {type(exc).__name__}") from exc
        if row is None:
            raise RepositoryUnavailableError("insert returned no row")
        return row[0]

    def get_run(self, run_id: UUID) -> dict[str, Any] | None:
        def run() -> dict[str, Any] | None:
            with self._transaction() as conn, conn.cursor(row_factory=dict_row) as cur:
                return cur.execute(
                    "select * from public.eval_runs where id = %s", (run_id,)
                ).fetchone()

        return self._with_retries(run)

    def list_completed_runs(self, kind: str, limit: int) -> list[EvalRunSummary]:
        def run() -> list[EvalRunSummary]:
            with (
                self._transaction() as conn,
                conn.cursor(row_factory=class_row(EvalRunSummary)) as cur,
            ):
                return cur.execute(_LIST_COMPLETED, (kind, limit)).fetchall()

        return self._with_retries(run)

    def get_completed_run(self, run_id: UUID) -> EvalRun | None:
        def run() -> EvalRun | None:
            with self._transaction() as conn, conn.cursor(row_factory=class_row(EvalRun)) as cur:
                return cur.execute(_GET_COMPLETED, (run_id,)).fetchone()

        return self._with_retries(run)

    def _with_retries[T](self, fn: Callable[[], T]) -> T:
        try:
            return call_with_retries(fn, retries=self._retries, retry_on=_UNAVAILABLE)
        except _UNAVAILABLE as exc:
            raise RepositoryUnavailableError(f"query failed: {type(exc).__name__}") from exc
