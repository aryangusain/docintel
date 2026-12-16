"""Retrieval playground: the full retrieval trace for one question, with no LLM call.

Same body, validation and quota as /api/query (one run uses one question from the daily
quota, consumed before retrieval). The response is the user's own chunk text, so it is sent
with ``Cache-Control: no-store``. Logs carry counts and timings only.
"""

import asyncio
import logging
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.api.auth import AuthenticatedUser, get_current_user
from app.api.query import QueryRequest, get_retriever, get_usage_repository, retrieval_config
from app.core.config import RetrievalConfig, Settings, get_settings
from app.core.errors import QuotaExceededError
from app.core.retrieval import RetrievalFilters, Retriever, StageTrace, refuses_before_llm
from app.core.usage import UsageRepository

PLAYGROUND_PATH = "/api/playground/retrieve"

logger = logging.getLogger(__name__)
router = APIRouter(tags=["playground"])


class PlaygroundChunk(BaseModel):
    filename: str
    page_number: int | None
    section: str | None
    text: str
    token_count: int


class PlaygroundResponse(BaseModel):
    config: RetrievalConfig  # the effective config: env defaults plus the request's overrides
    embed_ms: float
    search_ms: float
    total_ms: float
    stages: list[StageTrace]
    chunks: dict[UUID, PlaygroundChunk]  # exactly the chunks the stages name
    top_score: float | None
    threshold: float
    would_abstain: bool  # abstention layer 1, the rule answer_events applies


@router.post(PLAYGROUND_PATH)
async def playground_retrieve(
    body: QueryRequest,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    retriever: Annotated[Retriever, Depends(get_retriever)],
    usage: Annotated[UsageRepository, Depends(get_usage_repository)],
) -> PlaygroundResponse:
    config = retrieval_config(settings, body.retrieval)  # an invalid one costs no quota
    start = time.perf_counter()
    allowed = await asyncio.to_thread(usage.consume_query, user.user_id, settings.daily_query_quota)
    quota_ms = (time.perf_counter() - start) * 1000
    if not allowed:
        raise QuotaExceededError()
    result = await asyncio.to_thread(
        retriever.retrieve,
        user.user_id,  # always from the token, never from the request
        body.question,
        config,
        RetrievalFilters(document_ids=body.document_ids, file_types=body.file_types),
    )
    trace = result.trace
    traced = {item.chunk_id for stage in trace.stages for item in stage.items}
    chunks = {
        c.chunk_id: PlaygroundChunk(
            filename=c.filename,
            page_number=c.page_number,
            section=c.section,
            text=c.text,
            token_count=c.token_count,
        )
        for c in [*result.candidates, *result.chunks]
        if c.chunk_id in traced
    }
    top_score = trace.top_rerank_score()
    threshold = config.abstain_score_threshold
    would_abstain = refuses_before_llm(result.chunks, top_score, threshold)
    response.headers["Cache-Control"] = "no-store"
    logger.info(
        "playground user=%s chunks=%d final=%d top_score=%s would_abstain=%s quota_ms=%.0f "
        "total_ms=%.0f",
        user.user_id,
        len(chunks),
        len(result.chunks),
        "-" if top_score is None else f"{top_score:.2f}",
        would_abstain,
        quota_ms,
        trace.total_ms,
    )
    return PlaygroundResponse(
        config=config,
        embed_ms=trace.embed_ms,
        search_ms=trace.search_ms,
        total_ms=trace.total_ms,
        stages=trace.stages,
        chunks=chunks,
        top_score=top_score,
        threshold=threshold,
        would_abstain=would_abstain,
    )
