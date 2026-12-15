"""Typed domain exceptions. HTTP mapping lives in ``app.api.errors``.

Messages of the client-facing errors are written to be shown to the user: they never
contain file contents, tokens or internal details.
"""

from uuid import UUID


class AuthenticationError(Exception):
    """Credentials are missing or invalid. The message is an internal reason, never a token."""


class FileTooLargeError(Exception):
    """The upload exceeds the configured maximum size."""


class UnsupportedFileTypeError(Exception):
    """The content is not an allowed type, or does not match the file extension."""


class InvalidDocumentError(Exception):
    """The file has an allowed type but is empty, corrupt, encrypted or over a limit."""


class DuplicateDocumentError(Exception):
    """The user already has a non-failed document with the same content hash."""

    def __init__(self, existing_id: UUID) -> None:
        super().__init__("This file has already been uploaded.")
        self.existing_id = existing_id


class DocumentNotFoundError(Exception):
    """No such document for this user. One fixed message, so others' ids can't be probed."""

    def __init__(self) -> None:
        super().__init__("Document not found.")


class DocumentLimitError(Exception):
    """The user has reached the maximum number of documents."""


class RepositoryUnavailableError(Exception):
    """The database is unreachable, timed out or not configured."""


class StorageUnavailableError(Exception):
    """File storage is unreachable, failed or not configured."""
