"""PostgresEvalRepository against the Supabase test project. Deletes every row it saves."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.core.evaluation import NewEvalRun
from app.db.documents import create_pool
from app.db.eval_runs import PostgresEvalRepository

pytestmark = pytest.mark.integration


@pytest.fixture
def eval_repo(settings: Settings) -> Iterator[PostgresEvalRepository]:
    pool = create_pool(settings)
    pool.wait(timeout=settings.db_timeout_seconds * 2)
    try:
        yield PostgresEvalRepository(pool, settings)
    finally:
        pool.close()


def test_corpus_queries_are_scoped_to_the_user(eval_repo: PostgresEvalRepository) -> None:
    stranger = uuid4()
    assert eval_repo.corpus_documents(stranger) == []
    assert eval_repo.corpus_chunks(stranger) == []


def test_save_run_then_get_run_round_trips(eval_repo: PostgresEvalRepository) -> None:
    if not eval_repo.has_eval_columns():
        pytest.skip("apply 003_eval_runs.sql first")
    run = NewEvalRun(
        status="completed",
        kind="retrieval",
        strategy="integration-test",
        environment="local",
        question_count=2,
        dataset_version="0" * 64,
        git_sha=None,
        config={"defaults": {"rrf_k": 60}},
        metrics={"dense": {"overall": {"n": 2, "mrr": 0.5}}},
        per_query=[{"question_id": "DI-001"}],
    )
    run_id: UUID | None = None
    try:
        run_id = eval_repo.save_run(run)
        row = eval_repo.get_run(run_id)
        assert row is not None
        assert (row["status"], row["kind"], row["question_count"]) == ("completed", "retrieval", 2)
        assert row["metrics"] == run.metrics and row["per_query"] == run.per_query
        assert row["finished_at"] is not None
    finally:
        if run_id is not None:
            with eval_repo._transaction() as conn:
                conn.execute("delete from public.eval_runs where id = %s", (run_id,))
