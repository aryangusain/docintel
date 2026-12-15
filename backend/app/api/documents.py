"""Document upload, listing and deletion endpoints.

Sync (``def``) handlers: FastAPI runs them in its threadpool, which suits the sync
psycopg pool, httpx client and the CPU-bound validation.
"""

from datetime import datetime
from typing import Annotated, BinaryIO
from uuid import UUID

from fastapi import APIRouter, Depends, File, Request, UploadFile
from pydantic import BaseModel, ConfigDict

from app.api.auth import AuthenticatedUser, get_current_user
from app.core.config import Settings, get_settings
from app.core.documents import DocumentRepository, DocumentStatus, FileStorage
from app.core.errors import (
    FileTooLargeError,
    RepositoryUnavailableError,
    StorageUnavailableError,
)
from app.ingestion.delete import delete_document
from app.ingestion.pipeline import IndexingWorker
from app.ingestion.upload import register_upload
from app.ingestion.validate import MIB

DOCUMENTS_PATH = "/api/documents"
_READ_CHUNK_BYTES = 64 * 1024

router = APIRouter(prefix=DOCUMENTS_PATH, tags=["documents"])


class DocumentResponse(BaseModel):
    """Public view of a document. storage_path and content_hash are deliberately absent."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    status: DocumentStatus
    error_message: str | None
    created_at: datetime
    updated_at: datetime


def get_document_repository(request: Request) -> DocumentRepository:
    repository = getattr(request.app.state, "document_repository", None)
    if repository is None:
        raise RepositoryUnavailableError("database is not configured")
    return repository


def get_file_storage(request: Request) -> FileStorage:
    storage = getattr(request.app.state, "file_storage", None)
    if storage is None:
        raise StorageUnavailableError("storage is not configured")
    return storage


def get_indexer(request: Request) -> IndexingWorker:
    indexer = getattr(request.app.state, "indexer", None)
    if indexer is None:
        raise RepositoryUnavailableError("indexing is not configured")
    return indexer


def read_capped(stream: BinaryIO, max_bytes: int) -> bytes:
    """Read at most ``max_bytes + 1`` bytes; one byte over the limit means 413."""
    # shortcut: Starlette has already spooled the (Content-Length-capped) body to a temp
    # file, so this bounds memory, not disk; Nginx client_max_body_size lands in Phase 5.
    buffer = bytearray()
    while chunk := stream.read(min(_READ_CHUNK_BYTES, max_bytes + 1 - len(buffer))):
        buffer += chunk
        if len(buffer) > max_bytes:
            raise FileTooLargeError(f"The file exceeds the {max_bytes // MIB} MB limit.")
    return bytes(buffer)


@router.post("", status_code=201)
def upload_document(
    file: Annotated[UploadFile, File()],
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    repository: Annotated[DocumentRepository, Depends(get_document_repository)],
    storage: Annotated[FileStorage, Depends(get_file_storage)],
    indexer: Annotated[IndexingWorker, Depends(get_indexer)],
) -> DocumentResponse:
    data = read_capped(file.file, settings.max_file_size_mb * MIB)
    record = register_upload(
        user_id=user.user_id,  # always from the token, never from the request
        raw_filename=file.filename or "",
        data=data,
        settings=settings,
        repository=repository,
        storage=storage,
    )
    indexer.enqueue(record.id)  # only once the file is stored; the 201 still says 'pending'
    return DocumentResponse.model_validate(record)


@router.get("")
def list_documents(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    repository: Annotated[DocumentRepository, Depends(get_document_repository)],
) -> list[DocumentResponse]:
    return [DocumentResponse.model_validate(r) for r in repository.list_for_user(user.user_id)]


@router.delete("/{document_id}", status_code=204)
def delete_document_endpoint(
    document_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    repository: Annotated[DocumentRepository, Depends(get_document_repository)],
    storage: Annotated[FileStorage, Depends(get_file_storage)],
) -> None:
    delete_document(
        user_id=user.user_id,  # always from the token, never from the request
        document_id=document_id,
        repository=repository,
        storage=storage,
    )
