"""Delete a document: storage object first, then the row (its chunks cascade).

Depends only on the interfaces in ``app.core.documents``. Works for every status, so it is
also how a 'pending' row with no stored file is recovered.
"""

from uuid import UUID

from app.core.documents import DocumentRepository, FileStorage
from app.core.errors import DocumentNotFoundError


def delete_document(
    *,
    user_id: UUID,
    document_id: UUID,
    repository: DocumentRepository,
    storage: FileStorage,
) -> None:
    record = repository.get_for_user(user_id, document_id)
    if record is None:
        raise DocumentNotFoundError()
    # shortcut: a DELETE landing between register_upload's row insert and the end of its
    # storage upload leaves an orphaned object. The window is the whole upload including
    # retries (over 30 s with the default timeout and retries); add a sweep of objects
    # without a row if that ever matters.
    # Object first: if it fails, the row stays and a retry works (a missing object is success).
    storage.delete(record.storage_path)  # path from the row, never from the request
    repository.delete(user_id, document_id)  # zero rows (already gone) is not an error
