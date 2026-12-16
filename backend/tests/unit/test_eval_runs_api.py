import uuid
from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.eval_runs import get_eval_repository
from app.core.config import Settings, get_settings
from app.core.evaluation import EvalRun, EvalRunSummary
from app.db import eval_runs as db_eval_runs

NOW = datetime(2026, 12, 16, 9, 30, tzinfo=UTC)


def make_run(kind: str = "retrieval") -> EvalRun:
    return EvalRun(
        id=uuid.uuid4(),
        kind=kind,  # type: ignore[arg-type]
        environment="local",
        question_count=36,
        created_at=NOW,
        git_sha="abc1234",
        llm_model=None,
        strategy="ablations",
        dataset_version="f" * 64,
        finished_at=NOW,
        config={"git_dirty": False},
        metrics={"dense": {"overall": {"n": 36, "mrr": 0.5}}},
        per_query=[{"question_id": "DI-001"}],
    )


class FakeRepository:
    """Stands in for the SQL: it only ever holds completed runs (see the SQL test below)."""

    def __init__(self) -> None:
        self.runs = [make_run(), make_run("answer")]
        self.list_calls: list[tuple[str, int]] = []

    def list_completed_runs(self, kind: str, limit: int) -> list[EvalRunSummary]:
        self.list_calls.append((kind, limit))
        return [EvalRunSummary(**r.model_dump()) for r in self.runs if r.kind == kind]

    def get_completed_run(self, run_id: UUID) -> EvalRun | None:
        return next((r for r in self.runs if r.id == run_id), None)


@pytest.fixture
def repo() -> FakeRepository:
    return FakeRepository()


def make_app(
    repo: FakeRepository, monkeypatch: pytest.MonkeyPatch, *, authenticated: bool = True
) -> FastAPI:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    if authenticated:
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            user_id=uuid.uuid4(), email=None
        )
    app.dependency_overrides[get_eval_repository] = lambda: repo
    return app


@pytest.fixture
def client(repo: FakeRepository, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    return TestClient(make_app(repo, monkeypatch))


def test_without_token_is_401(repo: FakeRepository, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(make_app(repo, monkeypatch, authenticated=False))
    assert client.get("/api/eval/runs?kind=retrieval").status_code == 401
    assert client.get(f"/api/eval/runs/{repo.runs[0].id}").status_code == 401
    assert repo.list_calls == []


def test_list_has_summary_fields_only(client: TestClient, repo: FakeRepository) -> None:
    res = client.get("/api/eval/runs?kind=retrieval")
    assert res.status_code == 200
    (row,) = res.json()
    assert row == {
        "id": str(repo.runs[0].id),
        "kind": "retrieval",
        "environment": "local",
        "question_count": 36,
        "created_at": "2026-12-16T09:30:00Z",
        "git_sha": "abc1234",
        "llm_model": None,
    }
    assert repo.list_calls == [("retrieval", 50)]


@pytest.mark.parametrize("query", ["", "?kind=other", "?kind=retrieval&kind="])
def test_kind_is_required_and_checked(client: TestClient, query: str) -> None:
    assert client.get(f"/api/eval/runs{query}").status_code == 422


def test_get_returns_the_full_run(client: TestClient, repo: FakeRepository) -> None:
    run = repo.runs[1]
    body = client.get(f"/api/eval/runs/{run.id}").json()
    assert body["kind"] == "answer"
    assert body["metrics"] == run.metrics and body["config"] == run.config
    assert body["dataset_version"] == "f" * 64 and body["per_query"] == run.per_query
    assert "status" not in body and "error_message" not in body


def test_unknown_run_is_404(client: TestClient) -> None:
    res = client.get(f"/api/eval/runs/{uuid.uuid4()}")
    assert res.status_code == 404
    assert res.json() == {"detail": "Evaluation run not found."}


def test_bad_id_is_422(client: TestClient) -> None:
    assert client.get("/api/eval/runs/not-a-uuid").status_code == 422


def test_unconfigured_database_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    app = main_module.create_app()
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=uuid.uuid4(), email=None
    )
    app.state.eval_repository = None
    assert TestClient(app).get("/api/eval/runs?kind=answer").status_code == 503


@pytest.mark.parametrize("sql", [db_eval_runs._LIST_COMPLETED, db_eval_runs._GET_COMPLETED])
def test_both_api_queries_filter_completed_in_sql(sql: str) -> None:
    # The real filter is exercised against Postgres in tests/integration/test_eval_runs.py.
    assert "status = 'completed'" in " ".join(sql.split())
    assert "error_message" not in sql
