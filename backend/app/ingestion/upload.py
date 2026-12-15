"""Register an upload: validate, hash, insert a 'pending' row, store the file.

Depends only on the interfaces in ``app.core.documents``. Nothing is indexed here.
"""

import logging
from uuid import UUID, uuid4

from app.core.config import Settings
from app.core.documents import DocumentRecord, DocumentRepository, FileStorage, NewDocument
from app.ingestion.validate import validate_upload

logger = logging.getLogger(__name__)


def register_upload(
    *,
    user_id: UUID,
    raw_filename: str,
    data: bytes,
    settings: Settings,
    repository: DocumentRepository,
    storage: FileStorage,
) -> DocumentRecord:
    validated = validate_upload(data, raw_filename, settings)
    document_id = uuid4()
    doc = NewDocument(
        id=document_id,
        user_id=user_id,
        filename=validated.filename,
        mime_type=validated.mime_type,
        size_bytes=validated.size_bytes,
        page_count=validated.page_count,
        # The client filename is never part of the path.
        storage_path=f"{user_id}/{document_id}/{uuid4()}.{validated.extension}",
        content_hash=validated.content_hash,
    )

    result = repository.insert_pending(doc, settings.max_docs_per_user)
    try:
        _upload_or_clean_up(doc, data, repository, storage)
    finally:
        # The replaced 'failed' row is already gone (committed), so its object goes too,
        # whether or not the new upload succeeded.
        if result.replaced_storage_path:
            _delete_object_best_effort(storage, result.replaced_storage_path, document_id)
    return result.record


def _upload_or_clean_up(
    doc: NewDocument, data: bytes, repository: DocumentRepository, storage: FileStorage
) -> None:
    try:
        storage.upload(doc.storage_path, data, doc.mime_type)
    except Exception:
        logger.warning("storage upload failed for document %s; cleaning up", doc.id)
        # The upload may have landed before the error surfaced.
        _delete_object_best_effort(storage, doc.storage_path, doc.id)
        try:
            repository.delete(doc.user_id, doc.id)
        except Exception as exc:
            logger.error(
                "cleanup failed: row for document %s left without a file (%s)",
                doc.id,
                type(exc).__name__,
            )
        raise


def _delete_object_best_effort(storage: FileStorage, path: str, document_id: UUID) -> None:
    try:
        storage.delete(path)
    except Exception as exc:
        logger.error(
            "cleanup failed: orphaned storage object %s (upload of document %s): %s",
            path,
            document_id,
            type(exc).__name__,
        )
