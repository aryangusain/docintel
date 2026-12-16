"""Document records and the persistence/storage interfaces shared by api/ and ingestion/.

Implementations live in ``app.db`` and ``app.storage``; only ``app.main`` wires them in.
"""

from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict

type FileType = Literal["pdf", "docx", "txt"]

# The allowed upload types; also what the file-type filter matches documents.mime_type against.
MIME_TYPES: dict[FileType, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
}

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


class NewChunk(BaseModel):
    """One embedded chunk, ready to insert. user_id is not here: it comes from the document row."""

    model_config = ConfigDict(frozen=True)

    chunk_index: int
    page_number: int | None
    section: str | None
    char_start: int
    char_end: int
    text: str
    token_count: int
    embedding: list[float]


class ContextChunk(BaseModel):
    """One stored chunk, for showing a cited chunk with its neighbors."""

    model_config = ConfigDict(frozen=True)

    chunk_id: UUID
    chunk_index: int
    char_start: int  # offsets into the cleaned document text, as stored
    char_end: int
    text: str


class DocumentRepository(Protocol):
    def insert_pending(self, doc: NewDocument, max_docs: int) -> InsertResult:
        """Atomically enforce duplicate + per-user limit rules and insert a 'pending' row.

        Raises DuplicateDocumentError, DocumentLimitError or RepositoryUnavailableError.
        """
        ...

    def list_for_user(self, user_id: UUID) -> list[DocumentRecord]: ...

    def get_for_user(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None: ...

    def delete(self, user_id: UUID, document_id: UUID) -> None: ...

    def chunk_context(self, user_id: UUID, document_id: UUID, chunk_id: UUID) -> list[ContextChunk]:
        """The chunk and the chunks right before and after it, by chunk_index. Empty unless the
        chunk belongs to the user's 'ready' document. Raises RepositoryUnavailableError."""
        ...


class IndexingRepository(Protocol):
    """Status transitions for the background indexer, keyed by the queued document id."""

    def claim_pending(self, document_id: UUID) -> DocumentRecord | None:
        """Atomically move 'pending' to 'indexing'. None if gone or not pending."""
        ...

    def save_chunks(self, document_id: UUID, title: str | None, chunks: list[NewChunk]) -> bool:
        """In one transaction: lock the row, insert all chunks, set 'ready'.

        Writes nothing and returns False if the row is gone or no longer 'indexing'. Returns
        True if it is already 'ready' (a retry after a commit whose reply was lost).
        """
        ...

    def mark_failed(self, document_id: UUID, message: str) -> None:
        """Set 'failed' with a user-facing message if still 'pending' or 'indexing'."""
        ...

    def fail_interrupted(self, message: str) -> int:
        """Set every 'pending'/'indexing' row to 'failed'; returns how many."""
        ...


class FileStorage(Protocol):
    def upload(self, path: str, data: bytes, content_type: str) -> None:
        """Store bytes at ``path``. Raises StorageUnavailableError."""
        ...

    def download(self, path: str) -> bytes:
        """Return the bytes at ``path``. Raises StorageUnavailableError (also if missing)."""
        ...

    def delete(self, path: str) -> None:
        """Delete ``path``; a missing object is not an error. Raises StorageUnavailableError."""
        ...

    def signed_url(self, path: str, expires_in: int) -> str:
        """A URL that reads ``path`` for ``expires_in`` seconds. A secret: never log it.

        Raises StorageUnavailableError (also if the object is missing)."""
        ...
