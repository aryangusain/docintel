"""Shared fixtures for integration tests against the Supabase test project.

Needs DATABASE_URL, SUPABASE_URL, SUPABASE_SECRET_KEY and INTEGRATION_TEST_USER_ID; skips if any
is missing.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.core.documents import DocumentRecord
from app.db.documents import PostgresDocumentRepository, create_pool
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import FastEmbedReranker
from app.ingestion.pipeline import index_document
from app.ingestion.upload import register_upload
from app.storage.supabase import SupabaseStorage, create_storage


@pytest.fixture
def settings() -> Settings:
    s = Settings()  # type: ignore[call-arg]
    required = {
        "DATABASE_URL": s.database_url.get_secret_value(),
        "SUPABASE_URL": s.supabase_url,
        "SUPABASE_SECRET_KEY": s.supabase_secret_key.get_secret_value(),
        # Settings reads .env without exporting it, so this one must be a shell variable.
        "INTEGRATION_TEST_USER_ID (shell env, not .env)": os.environ.get(
            "INTEGRATION_TEST_USER_ID", ""
        ),
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        pytest.skip(f"integration settings missing: {', '.join(missing)}")
    return s


@pytest.fixture
def user_id() -> UUID:
    return UUID(os.environ["INTEGRATION_TEST_USER_ID"])


@pytest.fixture
def repo(settings: Settings) -> Iterator[PostgresDocumentRepository]:
    pool = create_pool(settings)
    pool.wait(timeout=settings.db_timeout_seconds * 2)
    try:
        yield PostgresDocumentRepository(pool, settings)
    finally:
        pool.close()


@pytest.fixture
def storage(settings: Settings) -> Iterator[SupabaseStorage]:
    s = create_storage(settings)
    try:
        yield s
    finally:
        s.close()


ANSWER = "The Zephyr pump is serviced every 37 days by replacing its ceramic impeller."
FILLER = "Quarterly budgets are reviewed by the finance committee in the main office. "


@pytest.fixture
def embedder(settings: Settings) -> FastEmbedEmbedder:
    return FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size)


@pytest.fixture
def reranker(settings: Settings) -> FastEmbedReranker:
    return FastEmbedReranker(
        settings.reranker_model, settings.reranker_batch_size, settings.reranker_threads
    )


@contextmanager
def indexed(
    data: bytes,
    filename: str,
    *,
    settings: Settings,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> Iterator[DocumentRecord]:
    """Upload and index ``data`` as the test user; remove the row and the object afterwards."""
    record = register_upload(
        user_id=user_id,
        raw_filename=filename,
        data=data,
        settings=settings,
        repository=repo,
        storage=storage,
    )
    try:
        index_document(
            record.id, repository=repo, storage=storage, embedder=embedder, settings=settings
        )
        ready = repo.get_for_user(user_id, record.id)
        assert ready is not None and ready.status == "ready"
        yield ready
    finally:  # both idempotent
        storage.delete(record.storage_path)
        repo.delete(user_id, record.id)


@pytest.fixture
def document(
    settings: Settings,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> Iterator[DocumentRecord]:
    data = f"Run {uuid4()}\n\n{FILLER * 60}\n\n{ANSWER}\n\n{FILLER * 60}\n".encode()
    with indexed(
        data,
        "pump-manual.txt",
        settings=settings,
        repo=repo,
        storage=storage,
        embedder=embedder,
        user_id=user_id,
    ) as record:
        yield record


ERROR_ANSWER = "Error E-4012 on the pump means the intake valve is blocked by debris."
PUMP_REPEAT = "The pump runs and the pump hums while the pump pumps. "


@pytest.fixture
def error_code_document(
    settings: Settings,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
) -> Iterator[DocumentRecord]:
    """One chunk repeats "pump" many times; a different chunk holds the E-4012 code."""
    data = (
        f"Run {uuid4()}\n\n{PUMP_REPEAT * 40}\n\n{FILLER * 60}\n\n{ERROR_ANSWER}\n\n{FILLER * 60}\n"
    ).encode()
    with indexed(
        data,
        "error-codes.txt",
        settings=settings,
        repo=repo,
        storage=storage,
        embedder=embedder,
        user_id=user_id,
    ) as record:
        yield record


@pytest.fixture
def fresh_usage(repo: PostgresDocumentRepository, user_id: UUID) -> Iterator[date]:
    """Remove the test user's usage row for today, and put it back in teardown.

    The restore runs even if the test fails, so the real quota is never left changed.
    """
    with repo._transaction() as conn:
        today_row = conn.execute("select current_date").fetchone()
        assert today_row is not None
        today: date = today_row[0]
        saved = conn.execute(
            "select query_count, upload_count, tokens_in, tokens_out from public.usage "
            "where user_id = %s and usage_date = %s",
            (user_id, today),
        ).fetchone()
        conn.execute(
            "delete from public.usage where user_id = %s and usage_date = %s", (user_id, today)
        )
    try:
        yield today
    finally:
        with repo._transaction() as conn:
            conn.execute(
                "delete from public.usage where user_id = %s and usage_date = %s",
                (user_id, today),
            )
            if saved is not None:
                conn.execute(
                    "insert into public.usage (user_id, usage_date, query_count, upload_count, "
                    "tokens_in, tokens_out) values (%s, %s, %s, %s, %s, %s)",
                    (user_id, today, *saved),
                )
