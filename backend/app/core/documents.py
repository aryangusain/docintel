"""Document records and the persistence/storage interfaces shared by api/ and ingestion/.

Implementations live in ``app.db`` and ``app.storage``; only ``app.main`` wires them in.
"""

from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

DocumentStatus = Literal["pending", "indexing", "ready", "failed"]


class NewDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    user_id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    storage_path: str
    content_hash: str


class DocumentRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    user_id: UUID
    filename: str
    mime_type: str
    size_bytes: int
    page_count: int | None
    storage_path: str
    content_hash: str
    status: DocumentStatus
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class InsertResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    record: DocumentRecord
    # Storage object of a 'failed' duplicate whose row was replaced; the caller deletes it.
    replaced_storage_path: str | None = None


class DocumentRepository(Protocol):
    def insert_pending(self, doc: NewDocument, max_docs: int) -> InsertResult:
        """Atomically enforce duplicate + per-user limit rules and insert a 'pending' row.

        Raises DuplicateDocumentError, DocumentLimitError or RepositoryUnavailableError.
        """
        ...

    def list_for_user(self, user_id: UUID) -> list[DocumentRecord]: ...

    def get_for_user(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None: ...

    def delete(self, user_id: UUID, document_id: UUID) -> None: ...


class FileStorage(Protocol):
    def upload(self, path: str, data: bytes, content_type: str) -> None:
        """Store bytes at ``path``. Raises StorageUnavailableError."""
        ...

    def delete(self, path: str) -> None:
        """Delete ``path``; a missing object is not an error. Raises StorageUnavailableError."""
        ...
