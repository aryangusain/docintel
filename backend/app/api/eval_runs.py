"""Saved evaluation runs for the dashboard. Read-only; runs are written only by the eval CLI.

Any signed-in user may read completed runs: they cover only the fixed sample corpus, and the
CLI's account check keeps private documents out of them. Failed and running runs are never
listed and are a 404 by id; the repository filters on status inside the SQL.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request

from app.api.auth import AuthenticatedUser, get_current_user
from app.core.errors import EvalRunNotFoundError, RepositoryUnavailableError
from app.core.evaluation import EvalRepository, EvalRun, EvalRunSummary

EVAL_RUNS_PATH = "/api/eval/runs"
MAX_LISTED_RUNS = 50

router = APIRouter(tags=["evaluation"])


def get_eval_repository(request: Request) -> EvalRepository:
    repository = getattr(request.app.state, "eval_repository", None)
    if repository is None:
        raise RepositoryUnavailableError("database is not configured")
    return repository


@router.get(EVAL_RUNS_PATH)
def list_runs(
    kind: Literal["retrieval", "answer"],
    _: Annotated[AuthenticatedUser, Depends(get_current_user)],
    repository: Annotated[EvalRepository, Depends(get_eval_repository)],
) -> list[EvalRunSummary]:
    return repository.list_completed_runs(kind, MAX_LISTED_RUNS)


@router.get(EVAL_RUNS_PATH + "/{run_id}")
def get_run(
    run_id: UUID,
    _: Annotated[AuthenticatedUser, Depends(get_current_user)],
    repository: Annotated[EvalRepository, Depends(get_eval_repository)],
) -> EvalRun:
    run = repository.get_completed_run(run_id)
    if run is None:
        raise EvalRunNotFoundError()
    return run
