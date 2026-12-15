"""Daily query quota against the Supabase test project. Restores the user's usage row."""

from datetime import date
from uuid import UUID

import pytest

from app.db.documents import PostgresDocumentRepository

pytestmark = pytest.mark.integration


def test_limit_two_allows_two_then_refuses(
    repo: PostgresDocumentRepository, user_id: UUID, fresh_usage: date
) -> None:
    assert [repo.consume_query(user_id, 2) for _ in range(3)] == [True, True, False]
    with repo._transaction() as conn:
        row = conn.execute(
            "select query_count from public.usage where user_id = %s and usage_date = %s",
            (user_id, fresh_usage),
        ).fetchone()
    assert row == (2,)  # the refused call counted nothing


def test_limit_below_one_is_rejected(repo: PostgresDocumentRepository, user_id: UUID) -> None:
    with pytest.raises(ValueError):
        repo.consume_query(user_id, 0)
