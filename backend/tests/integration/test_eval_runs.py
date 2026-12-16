"""PostgresEvalRepository against the Supabase test project. Deletes every row it saves."""

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.eval_runs import get_eval_repository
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


def _run(status: str) -> NewEvalRun:
    return NewEvalRun(
        status=status,  # type: ignore[arg-type]
        kind="answer",
        strategy="integration-test",
        environment="local",
        question_count=1,
        dataset_version="0" * 64,
        git_sha=None,
        config={},
        metrics={} if status == "failed" else {"counts": {"questions": 1}},
        error_message="boom" if status == "failed" else None,
    )


def test_failed_runs_are_never_listed_or_returned(
    eval_repo: PostgresEvalRepository, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    if not eval_repo.has_eval_columns():
        pytest.skip("apply 003_eval_runs.sql first")
    ids: list[UUID] = []
    try:
        ids.append(eval_repo.save_run(_run("completed")))
        ids.append(eval_repo.save_run(_run("failed")))
        done, failed = ids
        listed = {r.id for r in eval_repo.list_completed_runs("answer", 50)}
        assert done in listed and failed not in listed
        assert eval_repo.get_completed_run(failed) is None
        run = eval_repo.get_completed_run(done)
        assert run is not None and run.metrics == {"counts": {"questions": 1}}

        # Through the API, with the real repository.
        monkeypatch.setattr(main_module, "get_settings", lambda: settings)
        app = main_module.create_app()
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uuid4(), email=None
        )
        app.dependency_overrides[get_eval_repository] = lambda: eval_repo
        client = TestClient(app)
        assert client.get(f"/api/eval/runs/{failed}").status_code == 404
        assert client.get(f"/api/eval/runs/{done}").status_code == 200
        api_ids = {r["id"] for r in client.get("/api/eval/runs?kind=answer").json()}
        assert str(done) in api_ids and str(failed) not in api_ids
    finally:
        with eval_repo._transaction() as conn:
            for run_id in ids:
                conn.execute("delete from public.eval_runs where id = %s", (run_id,))
