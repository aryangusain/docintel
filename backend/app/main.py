"""FastAPI application factory and composition root (the only place wiring db/ and storage/)."""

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
from app.api.limits import MULTIPART_OVERHEAD_BYTES, UploadSizeLimitMiddleware
from app.core.config import get_settings
from app.db.documents import PostgresDocumentRepository, create_pool
from app.embedding.fastembed import FastEmbedEmbedder
from app.ingestion.pipeline import IndexingWorker, index_document, recover_interrupted
from app.ingestion.validate import MIB
from app.storage.supabase import create_storage

WORKER_STOP_TIMEOUT_SECONDS = 5


class MeResponse(BaseModel):
    user_id: UUID


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.validate_for_startup()  # at startup, never at import

    pool = create_pool(settings) if settings.database_url.get_secret_value() else None
    storage = (
        create_storage(settings)
        if settings.supabase_url and settings.supabase_secret_key.get_secret_value()
        else None
    )
    repository = PostgresDocumentRepository(pool, settings) if pool else None
    indexer: IndexingWorker | None = None
    if repository is not None and storage is not None:
        recover_interrupted(repository)  # before the worker starts and requests arrive
        embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size)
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
    # Unset resources make the document endpoints answer 503 (see app.api.documents).
    app.state.document_repository = repository
    app.state.file_storage = storage
    app.state.indexer = indexer
    try:
        yield
    finally:
        if indexer is not None:
            indexer.stop(WORKER_STOP_TIMEOUT_SECONDS)  # before the pool and client close
        if pool is not None:
            pool.close()
        if storage is not None:
            storage.close()


def _max_upload_request_bytes() -> int:
    return get_settings().max_file_size_mb * MIB + MULTIPART_OVERHEAD_BYTES


def create_app() -> FastAPI:
    app = FastAPI(title="DocIntel", lifespan=lifespan)
    register_error_handlers(app)
    # The last middleware added is the outermost. Any CORSMiddleware must be added AFTER
    # this line so it wraps the size limit and browsers can read the 411/413 responses.
    app.add_middleware(
        UploadSizeLimitMiddleware, path=DOCUMENTS_PATH, max_body_bytes=_max_upload_request_bytes
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/me")
    def me(user: Annotated[AuthenticatedUser, Depends(get_current_user)]) -> MeResponse:
        return MeResponse(user_id=user.user_id)

    app.include_router(documents_router)
    return app


app = create_app()
