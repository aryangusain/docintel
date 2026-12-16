"""Question answering over the user's documents, streamed as Server-Sent Events.

POST (the frontend uses fetch, not EventSource). Everything that can fail with a normal HTTP
status runs before the stream starts: auth, validation, quota, retrieval. Blocking work (DB,
embedding) runs in threads and returns its connection before streaming, so no DB connection
is held while the LLM streams. A client disconnect cancels the stream task (Starlette), which
closes every nested generator and with it the LLM call.

Events: ``token {"text"}``, ``done {"citations", "abstain", "unsupported", "truncated"}``
(see app.generation.answer), ``error {"code", "message"}``. Refusals still use quota. Logs
carry the outcome and top reranker score, never the question, answer or document text.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

from app.api.auth import AuthenticatedUser, get_current_user
from app.core.config import RetrievalConfig, Settings, get_settings
from app.core.documents import FileType
from app.core.errors import QuotaExceededError, RepositoryUnavailableError
from app.core.llm import LLM
from app.core.retrieval import RetrievalFilters, Retriever
from app.core.usage import UsageRepository
from app.generation.answer import AnswerEvent, answer_events

QUERY_PATH = "/api/query"
MAX_QUESTION_CHARS = 1000
MAX_DOCUMENT_IDS = 100
# The largest valid body (1000 JSON-escaped emoji, 100 ids) is about 16 KB.
MAX_QUERY_BODY_BYTES = 32 * 1024

logger = logging.getLogger(__name__)
router = APIRouter(tags=["query"])


class RetrievalOverrides(BaseModel):
    """Per-request retrieval parameters. Bounds and combination rules live in RetrievalConfig.

    user_id, the 'ready' status and the abstention threshold are not fields, so extra="forbid"
    rejects them. strict: no "5" for 5, no 1 for true.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    dense_candidates: int | None = None
    keyword_candidates: int | None = None
    rerank_candidates: int | None = None
    final_context_chunks: int | None = None
    rrf_k: int | None = None
    context_token_budget: int | None = None
    use_keyword: bool | None = None
    use_rrf: bool | None = None
    use_rerank: bool | None = None
    use_dedup: bool | None = None


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # no client-supplied user_id

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS)
    ]
    document_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=MAX_DOCUMENT_IDS)
    file_types: list[FileType] | None = Field(default=None, min_length=1, max_length=3)
    retrieval: RetrievalOverrides | None = None

    @field_validator("question")
    @classmethod
    def _no_nul(cls, question: str) -> str:
        # Postgres text cannot hold NUL, and the question is an SQL parameter of keyword search.
        if "\x00" in question:
            raise ValueError("question must not contain NUL characters")
        return question


def retrieval_config(settings: Settings, overrides: RetrievalOverrides | None) -> RetrievalConfig:
    """The env defaults with the request's overrides, fully re-validated.

    Raises RequestValidationError (422). Its errors carry loc, msg and type only, and the
    error handler sends no input or ctx, so no submitted value is echoed.
    """
    defaults = settings.retrieval_defaults()
    if overrides is None:
        return defaults
    try:
        return defaults.with_overrides(**overrides.model_dump(exclude_none=True))
    except ValidationError as exc:
        errors = [
            {"loc": ("body", "retrieval", *err["loc"]), "msg": err["msg"], "type": err["type"]}
            for err in exc.errors(include_url=False, include_context=False, include_input=False)
        ]
        raise RequestValidationError(errors) from None


def get_retriever(request: Request) -> Retriever:
    retriever = getattr(request.app.state, "retriever", None)
    if retriever is None:
        raise RepositoryUnavailableError("retrieval is not configured")
    return retriever


def get_usage_repository(request: Request) -> UsageRepository:
    usage = getattr(request.app.state, "usage_repository", None)
    if usage is None:
        raise RepositoryUnavailableError("usage tracking is not configured")
    return usage


def get_llm(request: Request) -> LLM:
    llm = getattr(request.app.state, "llm", None)
    if llm is None:
        raise RepositoryUnavailableError("LLM is not configured")  # 503, like other backends
    return llm


@router.post(QUERY_PATH)
async def query(
    body: QueryRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    retriever: Annotated[Retriever, Depends(get_retriever)],
    usage: Annotated[UsageRepository, Depends(get_usage_repository)],
    llm: Annotated[LLM, Depends(get_llm)],
) -> StreamingResponse:
    config = retrieval_config(settings, body.retrieval)  # an invalid one costs no quota
    start = time.perf_counter()
    # Before any retrieval or LLM work. Counted even if no chunks match (decision 2).
    allowed = await asyncio.to_thread(usage.consume_query, user.user_id, settings.daily_query_quota)
    quota_ms = (time.perf_counter() - start) * 1000
    if not allowed:
        raise QuotaExceededError()
    start = time.perf_counter()
    result = await asyncio.to_thread(
        retriever.retrieve,
        user.user_id,  # always from the token, never from the request
        body.question,
        config,
        RetrievalFilters(document_ids=body.document_ids, file_types=body.file_types),
    )
    chunks = result.chunks  # the trace stays server-side
    top_score = result.trace.top_rerank_score()
    retrieval_ms = (time.perf_counter() - start) * 1000
    return StreamingResponse(
        _sse(
            answer_events(
                body.question,
                chunks,
                llm,
                top_score=top_score,
                threshold=config.abstain_score_threshold,
            ),
            user.user_id,
            len(chunks),
            top_score,
            quota_ms,
            retrieval_ms,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse(
    events: AsyncIterator[AnswerEvent],
    user_id: UUID,
    chunk_count: int,
    top_score: float | None,
    quota_ms: float,
    retrieval_ms: float,
) -> AsyncIterator[bytes]:
    start = time.perf_counter()
    first_token_ms: float | None = None
    outcome = "disconnected"  # replaced unless the client leaves before the end
    cited = invalid = redactions = 0
    try:
        async with aclosing(events) as stream:
            async for event in stream:
                if event.event == "token" and first_token_ms is None:
                    first_token_ms = (time.perf_counter() - start) * 1000
                elif event.event == "done":
                    outcome = event.outcome or "ok"
                    cited, invalid = len(event.data["citations"]), event.invalid_citations
                    redactions = event.redactions
                elif event.event == "error":
                    outcome = event.data["code"]
                data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
                yield f"event: {event.event}\ndata: {data}\n\n".encode()
    finally:
        logger.info(
            "query user=%s outcome=%s top_score=%s chunks=%d quota_ms=%.0f retrieval_ms=%.0f "
            "first_token_ms=%s total_ms=%.0f citations=%d invalid_citations=%d redactions=%d",
            user_id,
            outcome,
            "-" if top_score is None else f"{top_score:.2f}",
            chunk_count,
            quota_ms,
            retrieval_ms,
            "-" if first_token_ms is None else f"{first_token_ms:.0f}",
            quota_ms + retrieval_ms + (time.perf_counter() - start) * 1000,
            cited,
            invalid,
            redactions,
        )
