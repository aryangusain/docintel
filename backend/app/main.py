"""FastAPI application factory and composition root (the only place wiring db/ and storage/)."""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from app.api.auth import AuthenticatedUser, get_current_user
from app.api.documents import DOCUMENTS_PATH
from app.api.documents import router as documents_router
from app.api.errors import register_error_handlers
from app.api.eval_runs import router as eval_runs_router
from app.api.limits import MULTIPART_OVERHEAD_BYTES, BodyLimit, BodySizeLimitMiddleware
from app.api.playground import PLAYGROUND_PATH
from app.api.playground import router as playground_router
from app.api.query import MAX_QUERY_BODY_BYTES, QUERY_PATH
from app.api.query import router as query_router
from app.api.sources import router as sources_router
from app.core.config import get_settings
from app.core.logs import configure_logging
from app.db.documents import PostgresDocumentRepository, create_pool
from app.db.eval_runs import PostgresEvalRepository
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import FastEmbedReranker
from app.generation.gemini import GeminiLLM
from app.ingestion.pipeline import IndexingWorker, index_document, recover_interrupted
from app.ingestion.validate import MIB
from app.retrieval.hybrid import HybridRetriever
from app.storage.supabase import create_storage

WORKER_STOP_TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


class MeResponse(BaseModel):
    user_id: UUID


def _warm_up(embedder: FastEmbedEmbedder, reranker: FastEmbedReranker) -> None:
    """Load both models before the first question (download included). Never raises."""
    try:
        embedder.embed_query("warm up")
        reranker.score("warm up", ["warm up"])
        logger.info("models warmed up")
    except Exception as exc:  # a failed warm-up only means a slower first question
        logger.warning("model warm-up failed: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)  # first, so startup problems are logged too
    settings.validate_for_startup()  # at startup, never at import

    pool = create_pool(settings) if settings.database_url.get_secret_value() else None
    storage = (
        create_storage(settings)
        if settings.supabase_url and settings.supabase_secret_key.get_secret_value()
        else None
    )
    repository = PostgresDocumentRepository(pool, settings) if pool else None
    # One model instance for indexing and questions (loaded lazily, on first use).
    embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size)
    reranker = FastEmbedReranker(
        settings.reranker_model, settings.reranker_batch_size, settings.reranker_threads
    )
    if settings.environment == "production":  # never in tests or CI: no model downloads
        threading.Thread(
            target=_warm_up, args=(embedder, reranker), name="model-warm-up", daemon=True
        ).start()
    llm = GeminiLLM(settings) if settings.gemini_api_key.get_secret_value() else None
    indexer: IndexingWorker | None = None
    if repository is not None and storage is not None:
        recover_interrupted(repository)  # before the worker starts and requests arrive
        indexer = IndexingWorker(
            partial(
                index_document,
                repository=repository,
                storage=storage,
                embedder=embedder,
                settings=settings,
            )
        )
        indexer.start()
    # Unset resources make the endpoints answer 503 (see app.api.documents, app.api.query).
    app.state.document_repository = repository
    app.state.file_storage = storage
    app.state.indexer = indexer
    app.state.retriever = HybridRetriever(embedder, repository, reranker) if repository else None
    app.state.usage_repository = repository
    app.state.eval_repository = PostgresEvalRepository(pool, settings) if pool else None
    app.state.llm = llm
    try:
        yield
    finally:
        if indexer is not None:
            indexer.stop(WORKER_STOP_TIMEOUT_SECONDS)  # before the pool and client close
        if pool is not None:
            pool.close()
        if storage is not None:
            storage.close()
        if llm is not None:
            await llm.aclose()


def _max_upload_request_bytes() -> int:
    return get_settings().max_file_size_mb * MIB + MULTIPART_OVERHEAD_BYTES


def create_app() -> FastAPI:
    app = FastAPI(title="DocIntel", lifespan=lifespan)
    register_error_handlers(app)
    # The last middleware added is the outermost. Any CORSMiddleware must be added AFTER
    # this line so it wraps the size limit and browsers can read the 411/413 responses.
    app.add_middleware(
        BodySizeLimitMiddleware,
        limits={
            DOCUMENTS_PATH: BodyLimit(
                _max_upload_request_bytes, "The file exceeds the maximum upload size."
            ),
            QUERY_PATH: BodyLimit(lambda: MAX_QUERY_BODY_BYTES, "Request body is too large."),
            # The same body as /api/query.
            PLAYGROUND_PATH: BodyLimit(lambda: MAX_QUERY_BODY_BYTES, "Request body is too large."),
        },
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/me")
    def me(user: Annotated[AuthenticatedUser, Depends(get_current_user)]) -> MeResponse:
        return MeResponse(user_id=user.user_id)

    app.include_router(documents_router)
    app.include_router(query_router)
    app.include_router(playground_router)
    app.include_router(eval_runs_router)
    app.include_router(sources_router)
    return app


app = create_app()
