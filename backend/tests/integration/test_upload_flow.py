"""Real flow against the Supabase test project. Deselected by default and in CI.

Needs DATABASE_URL, SUPABASE_URL, SUPABASE_SECRET_KEY, migration 002 applied, and
INTEGRATION_TEST_USER_ID (an existing auth.users id with fewer than 10 documents).
Removes every row and object it creates.
"""

import os
from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.core.errors import DuplicateDocumentError
from app.db.documents import PostgresDocumentRepository, create_pool
from app.ingestion.upload import register_upload
from app.storage.supabase import SupabaseStorage, create_storage

pytestmark = pytest.mark.integration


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


def test_statement_timeout_is_set_per_transaction(
    settings: Settings, repo: PostgresDocumentRepository
) -> None:
    with repo._transaction() as conn:
        row = conn.execute(
            "select setting from pg_settings where name = 'statement_timeout'"
        ).fetchone()
    assert row is not None
    assert int(row[0]) == round(settings.db_timeout_seconds * 1000)


def test_upload_register_list_and_cleanup(
    settings: Settings,
    user_id: UUID,
    repo: PostgresDocumentRepository,
    storage: SupabaseStorage,
) -> None:
    data = f"DocIntel integration test {uuid4()}\n".encode()  # unique hash per run
    record = None
    try:
        record = register_upload(
            user_id=user_id,
            raw_filename="integration.txt",
            data=data,
            settings=settings,
            repository=repo,
            storage=storage,
        )
        assert record.status == "pending"
        assert record.storage_path.startswith(f"{user_id}/{record.id}/")

        stored = storage._client.get(
            f"/object/{settings.supabase_storage_bucket}/{record.storage_path}"
        )
        assert stored.status_code == 200
        assert stored.content == data

        assert record.id in {d.id for d in repo.list_for_user(user_id)}
        assert record.id not in {d.id for d in repo.list_for_user(uuid4())}

        with pytest.raises(DuplicateDocumentError) as dup:
            register_upload(
                user_id=user_id,
                raw_filename="again.txt",
                data=data,
                settings=settings,
                repository=repo,
                storage=storage,
            )
        assert dup.value.existing_id == record.id
    finally:
        if record is not None:
            storage.delete(record.storage_path)
            repo.delete(user_id, record.id)

    assert record is not None
    assert record.id not in {d.id for d in repo.list_for_user(user_id)}
    storage.delete(record.storage_path)  # already gone: the 404 path must not raise
