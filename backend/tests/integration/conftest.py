"""Shared fixtures for integration tests against the Supabase test project.

Needs DATABASE_URL, SUPABASE_URL, SUPABASE_SECRET_KEY and INTEGRATION_TEST_USER_ID; skips if any
is missing.
"""

import os
from collections.abc import Iterator
from uuid import UUID

import pytest

from app.core.config import Settings
from app.db.documents import PostgresDocumentRepository, create_pool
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
