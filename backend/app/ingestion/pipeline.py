"""Background indexing: claim a 'pending' document, parse, chunk, embed, save, set 'ready'.

Depends only on the interfaces in ``app.core``. One worker thread indexes one document at a
time. Chunks are written only by the final save transaction, so a failure at any step leaves
no partial chunks; the row becomes 'failed' with a user-facing message and the details go to
the logs only.
"""

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from uuid import UUID

from app.core.config import Settings
from app.core.documents import (
    DocumentRecord,
    FileStorage,
    IndexingRepository,
    NewChunk,
)
from app.core.embedding import Embedder
from app.core.errors import InvalidDocumentError
from app.ingestion.chunk import chunk_document
from app.ingestion.parse import NO_TEXT, TOO_LONG, parse_document
from app.ingestion.validate import MIB

logger = logging.getLogger(__name__)

GENERIC_FAILURE = "Indexing failed. Upload the file again."
INTERRUPTED = "Indexing was interrupted. Upload the file again."


def index_document(
    document_id: UUID,
    *,
    repository: IndexingRepository,
    storage: FileStorage,
    embedder: Embedder,
    settings: Settings,
) -> None:
    """Index one queued document. Never raises: every failure ends in 'failed' or a log."""
    try:
        record = repository.claim_pending(document_id)
    except Exception:
        logger.exception("indexing: claim failed for document %s", document_id)
        _mark_failed(repository, document_id, GENERIC_FAILURE)
        return
    if record is None:
        logger.info("indexing: document %s is gone or no longer pending; skipped", document_id)
        return

    try:
        _index(record, repository=repository, storage=storage, embedder=embedder, settings=settings)
    except InvalidDocumentError as exc:
        # The message is written for users; the chained cause (if any) is for the logs.
        logger.warning("indexing: document %s rejected: %s", document_id, exc, exc_info=True)
        _mark_failed(repository, document_id, str(exc))
    except Exception:
        logger.exception("indexing: document %s failed", document_id)
        _mark_failed(repository, document_id, GENERIC_FAILURE)


def _index(
    record: DocumentRecord,
    *,
    repository: IndexingRepository,
    storage: FileStorage,
    embedder: Embedder,
    settings: Settings,
) -> None:
    started = time.perf_counter()
    data = storage.download(record.storage_path)  # path from the row, never from a request
    if len(data) > settings.max_file_size_mb * MIB:  # defence in depth; checked at upload
        raise InvalidDocumentError(f"The file exceeds the {settings.max_file_size_mb} MB limit.")

    parsed = parse_document(data, record.mime_type)
    drafts = chunk_document(
        parsed,
        embedder.tokenizer(),
        chunk_size=settings.chunk_size_tokens,
        overlap=settings.chunk_overlap_tokens,
    )
    if not drafts:  # e.g. only zero-width characters: never 'ready' with no chunks
        raise InvalidDocumentError(NO_TEXT)
    if len(drafts) > settings.max_chunks_per_document:
        raise InvalidDocumentError(TOO_LONG)

    vectors = embedder.embed([d.text for d in drafts])
    if len(vectors) != len(drafts):
        raise RuntimeError(f"{len(vectors)} embeddings for {len(drafts)} chunks")
    chunks = [NewChunk(**asdict(d), embedding=v) for d, v in zip(drafts, vectors, strict=True)]

    if not repository.save_chunks(record.id, parsed.title, chunks):
        logger.info("indexing: document %s was deleted during indexing; nothing written", record.id)
        return
    logger.info(
        "indexing: document %s ready pages=%s chunks=%d tokens=%d duration_ms=%d",
        record.id,
        parsed.page_count,
        len(chunks),
        sum(c.token_count for c in chunks),
        round((time.perf_counter() - started) * 1000),
    )


def _mark_failed(repository: IndexingRepository, document_id: UUID, message: str) -> None:
    try:
        repository.mark_failed(document_id, message)
    except Exception as exc:
        logger.error(
            "indexing: could not mark document %s failed (%s); startup recovery will",
            document_id,
            type(exc).__name__,
        )


def recover_interrupted(repository: IndexingRepository) -> None:
    """At startup, fail rows a previous process left 'pending' or 'indexing'."""
    # shortcut: assumes a single backend process. With several, this would fail documents
    # another live process is indexing; switch to a lease/heartbeat column before scaling out.
    try:
        count = repository.fail_interrupted(INTERRUPTED)
    except Exception as exc:
        logger.error("indexing: startup recovery failed (%s)", type(exc).__name__)
        return
    if count:
        logger.warning("indexing: marked %d interrupted document(s) failed", count)


class IndexingWorker:
    """One daemon thread that indexes queued document ids one at a time."""

    def __init__(self, index: Callable[[UUID], None]) -> None:
        self._index = index
        self._queue: queue.Queue[UUID | None] = queue.Queue()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="indexing-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, document_id: UUID) -> None:
        self._queue.put(document_id)

    def stop(self, timeout: float) -> None:
        """Stop after the current document. Queued ones stay 'pending' for startup recovery."""
        self._stopping.set()
        self._queue.put(None)  # wakes the thread if it is waiting on an empty queue
        if self._thread.is_alive():
            self._thread.join(timeout)
        if self._thread.is_alive():
            logger.warning("indexing: worker still busy at shutdown; recovery will fail its job")

    def _run(self) -> None:
        while True:
            document_id = self._queue.get()
            if self._stopping.is_set() or document_id is None:
                return
            try:
                self._index(document_id)
            except Exception:  # index_document never raises; this keeps the thread alive anyway
                logger.exception("indexing: unexpected error for document %s", document_id)
