"""Open a cited source: a short-lived signed URL for PDFs, the stored chunk with its neighbors
for DOCX/TXT.

Both filter by the token's user_id inside the SQL and answer 404 for another user's, a deleted
or an unknown document (one message, so ids cannot be probed). Signed URLs are never logged.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.api.auth import AuthenticatedUser, get_current_user
from app.api.documents import DOCUMENTS_PATH, get_document_repository, get_file_storage
from app.core.config import Settings, get_settings
from app.core.documents import MIME_TYPES, ContextChunk, DocumentRepository, FileStorage
from app.core.errors import DocumentNotFoundError

router = APIRouter(prefix=DOCUMENTS_PATH, tags=["sources"])

GAP_SEPARATOR = "\n\n"  # between neighbors that do not touch, so words never run together


class SourceUrlResponse(BaseModel):
    url: str
    expires_in: int


class SourceContextResponse(BaseModel):
    """Three strings, so the browser never slices by offsets (Python counts code points,
    JavaScript UTF-16 units)."""

    before: str
    highlight: str
    after: str


@router.get("/{document_id}/source-url")
def source_url(
    document_id: UUID,
    response: Response,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    settings: Annotated[Settings, Depends(get_settings)],
    repository: Annotated[DocumentRepository, Depends(get_document_repository)],
    storage: Annotated[FileStorage, Depends(get_file_storage)],
) -> SourceUrlResponse:
    record = repository.get_for_user(user.user_id, document_id)  # user_id in the SQL
    if record is None or record.status != "ready" or record.mime_type != MIME_TYPES["pdf"]:
        raise DocumentNotFoundError()
    url = storage.signed_url(record.storage_path, settings.signed_url_seconds)
    response.headers["Cache-Control"] = "no-store"
    return SourceUrlResponse(url=url, expires_in=settings.signed_url_seconds)


@router.get("/{document_id}/chunks/{chunk_id}/context")
def source_context(
    document_id: UUID,
    chunk_id: UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    repository: Annotated[DocumentRepository, Depends(get_document_repository)],
) -> SourceContextResponse:
    rows = repository.chunk_context(user.user_id, document_id, chunk_id)  # user_id in the SQL
    parts = split_context(rows, chunk_id)
    if parts is None:
        raise DocumentNotFoundError()
    before, highlight, after = parts
    return SourceContextResponse(before=before, highlight=highlight, after=after)


def split_context(rows: list[ContextChunk], chunk_id: UUID) -> tuple[str, str, str] | None:
    """``(before, highlight, after)``: the neighbors without the text they share with the cited
    chunk (chunks overlap), joined by a blank line where they do not touch it. The highlight
    is the whole cited chunk. None if the cited chunk is not among the rows."""
    cited = next((r for r in rows if r.chunk_id == chunk_id), None)
    if cited is None:
        return None
    prev = next((r for r in rows if r.chunk_index == cited.chunk_index - 1), None)
    nxt = next((r for r in rows if r.chunk_index == cited.chunk_index + 1), None)
    before = after = ""
    if prev is not None:
        keep = _clamp(cited.char_start - prev.char_start, len(prev.text))
        before = prev.text[:keep]
        if prev.char_end < cited.char_start:
            before += GAP_SEPARATOR
    if nxt is not None:
        skip = _clamp(cited.char_end - nxt.char_start, len(nxt.text))
        after = nxt.text[skip:]
        if nxt.char_start > cited.char_end:
            after = GAP_SEPARATOR + after
    return before, cited.text, after


def _clamp(value: int, upper: int) -> int:
    return max(0, min(value, upper))
