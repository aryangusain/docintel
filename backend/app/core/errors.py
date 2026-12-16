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


class EvalRunNotFoundError(Exception):
    """No completed evaluation run with this id. Failed and running runs are never exposed."""

    def __init__(self) -> None:
        super().__init__("Evaluation run not found.")


class DocumentLimitError(Exception):
    """The user has reached the maximum number of documents."""


class RepositoryUnavailableError(Exception):
    """The database is unreachable, timed out or not configured."""


class StorageUnavailableError(Exception):
    """File storage is unreachable, failed or not configured."""


class LLMRateLimitedError(Exception):
    """The LLM provider rate-limited the request (HTTP 429)."""

    def __init__(self, daily: bool = False) -> None:
        super().__init__("The AI service is busy. Please try again in a minute.")
        self.daily = daily  # a per-day quota: waiting a minute will not help


class LLMInvalidOutputError(Exception):
    """Structured output was cut off or did not match the schema (evaluation judge only)."""

    def __init__(self) -> None:
        super().__init__("The model returned invalid structured output.")


class LLMUnavailableError(Exception):
    """The LLM call failed, timed out or broke off mid-stream."""

    def __init__(self) -> None:
        super().__init__("The answer could not be generated. Please try again.")


class LLMIncompleteError(Exception):
    """The model produced no usable answer: blocked, stopped for safety or other reasons."""

    def __init__(self) -> None:
        super().__init__("The answer was blocked or incomplete. Try rephrasing the question.")


class QuotaExceededError(Exception):
    """The user has used up today's question quota."""

    def __init__(self) -> None:
        super().__init__("Daily question limit reached. Try again tomorrow.")


class RerankerBusyError(Exception):
    """Another rerank held the model longer than the caller may wait; use the previous order."""


class RerankerLoadError(Exception):
    """The reranker model failed to load recently; loading is not retried yet."""
