import logging
import re
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import pymupdf
import pytest

from app.core.config import Settings
from app.core.documents import DocumentRecord, NewChunk
from app.core.embedding import EMBEDDING_DIM
from app.core.errors import RepositoryUnavailableError, StorageUnavailableError
from app.ingestion.parse import NO_TEXT, TOO_LONG, UNREADABLE
from app.ingestion.pipeline import (
    GENERIC_FAILURE,
    INTERRUPTED,
    IndexingWorker,
    index_document,
    recover_interrupted,
)
from app.ingestion.validate import MIB, MIME_TYPES

USER = uuid.uuid4()
TEXT = ("Paragraph one about indexing.\n" * 40).encode()
DETAIL = "internal-detail-xyz"  # must reach the logs, never error_message


class FakeRepository:
    """Mirrors the SQL: claim only from pending, save locks the row and takes its user_id."""

    def __init__(self) -> None:
        self.rows: dict[UUID, DocumentRecord] = {}
        self.chunks: dict[UUID, list[tuple[UUID, NewChunk]]] = {}
        self.saved_titles: dict[UUID, str | None] = {}
        self.fail: set[str] = set()
        self.before_save: Callable[[], None] = lambda: None

    def add(self, status: str = "pending", mime: str = "text/plain") -> DocumentRecord:
        now = datetime.now(UTC)
        doc_id = uuid.uuid4()
        record = DocumentRecord(
            id=doc_id,
            user_id=USER,
            filename="f",
            mime_type=mime,
            size_bytes=1,
            page_count=None,
            storage_path=f"{USER}/{doc_id}/x",
            content_hash="0" * 64,
            status=status,  # type: ignore[arg-type]
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        self.rows[doc_id] = record
        return record

    def _set(self, doc_id: UUID, **changes: object) -> None:
        self.rows[doc_id] = self.rows[doc_id].model_copy(update=changes)

    def claim_pending(self, document_id: UUID) -> DocumentRecord | None:
        if "claim" in self.fail:
            raise RepositoryUnavailableError(DETAIL)
        row = self.rows.get(document_id)
        if row is None or row.status != "pending":
            return None
        self._set(document_id, status="indexing")
        return self.rows[document_id]

    def save_chunks(self, document_id: UUID, title: str | None, chunks: list[NewChunk]) -> bool:
        self.before_save()
        if "save" in self.fail:
            raise RepositoryUnavailableError(DETAIL)
        row = self.rows.get(document_id)
        if row is None:
            return False
        if row.status == "ready":
            return True
        if row.status != "indexing":
            return False
        self.chunks[document_id] = [(row.user_id, c) for c in chunks]
        self.saved_titles[document_id] = title
        self._set(document_id, status="ready")
        return True

    def mark_failed(self, document_id: UUID, message: str) -> None:
        if "mark_failed" in self.fail:
            raise RepositoryUnavailableError(DETAIL)
        row = self.rows.get(document_id)
        if row is not None and row.status in ("pending", "indexing"):
            self._set(document_id, status="failed", error_message=message)

    def fail_interrupted(self, message: str) -> int:
        if "recover" in self.fail:
            raise RepositoryUnavailableError(DETAIL)
        stuck = [r.id for r in self.rows.values() if r.status in ("pending", "indexing")]
        for doc_id in stuck:
            self._set(doc_id, status="failed", error_message=message)
        return len(stuck)

    def delete(self, document_id: UUID) -> None:
        self.rows.pop(document_id, None)
        self.chunks.pop(document_id, None)  # cascade


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.downloads: list[str] = []

    def download(self, path: str) -> bytes:
        self.downloads.append(path)
        if path not in self.objects:
            raise StorageUnavailableError(f"storage GET failed with status 404 {DETAIL}")
        return self.objects[path]

    def upload(self, path: str, data: bytes, content_type: str) -> None:
        self.objects[path] = data

    def delete(self, path: str) -> None:
        self.objects.pop(path, None)


_TOKEN = re.compile(r"\w+|[^\w\s​]")


class FakeTokenizer:
    max_length = 512

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        return [m.span() for m in _TOKEN.finditer(text)]

    def count(self, text: str) -> int:
        return len(self.token_spans(text)) + 2


class FakeEmbedder:
    def __init__(self) -> None:
        self.fail_tokenizer = False
        self.fail_embed = False
        self.wrong_count = False
        self.on_embed: Callable[[], None] = lambda: None

    def tokenizer(self) -> FakeTokenizer:
        if self.fail_tokenizer:
            raise OSError(f"model download failed {DETAIL}")
        return FakeTokenizer()

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.on_embed()
        if self.fail_embed:
            raise RuntimeError(DETAIL)
        n = len(texts) - 1 if self.wrong_count else len(texts)
        return [[0.25] * EMBEDDING_DIM for _ in range(n)]


class Env:
    def __init__(self, **settings: object) -> None:
        self.settings = Settings(  # type: ignore[call-arg]
            _env_file=None,
            gemini_model="test-model",
            chunk_size_tokens=64,
            chunk_overlap_tokens=8,
            **settings,
        )
        self.repo = FakeRepository()
        self.storage = FakeStorage()
        self.embedder = FakeEmbedder()

    def add(self, data: bytes = TEXT, mime: str = "text/plain") -> DocumentRecord:
        record = self.repo.add(mime=mime)
        self.storage.objects[record.storage_path] = data
        return record

    def run(self, document_id: UUID) -> None:
        index_document(
            document_id,
            repository=self.repo,
            storage=self.storage,
            embedder=self.embedder,
            settings=self.settings,
        )


@pytest.fixture
def env() -> Env:
    return Env()


def test_happy_path_sets_ready_with_embedded_chunks(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    record = env.add()
    env.run(record.id)
    assert env.repo.rows[record.id].status == "ready"
    saved = env.repo.chunks[record.id]
    assert len(saved) > 1
    assert all(user_id == USER for user_id, _ in saved)  # from the row
    assert [c.chunk_index for _, c in saved] == list(range(len(saved)))
    assert all(len(c.embedding) == EMBEDDING_DIM for _, c in saved)
    assert env.storage.downloads == [record.storage_path]
    line = next(r.getMessage() for r in caplog.records if "ready" in r.getMessage())
    assert f"chunks={len(saved)}" in line and "duration_ms=" in line and "pages=None" in line


def test_pdf_title_and_page_count_are_used(env: Env) -> None:
    doc = pymupdf.open()
    for _ in range(2):
        doc.new_page().insert_text((72, 72), "Some page text here.")
    doc.set_metadata({"title": "Report"})
    data = doc.tobytes()
    doc.close()
    record = env.add(data, MIME_TYPES["pdf"])
    env.run(record.id)
    assert env.repo.saved_titles[record.id] == "Report"
    assert [c.page_number for _, c in env.repo.chunks[record.id]] == [1, 2]


def test_document_deleted_before_claim_is_skipped(env: Env) -> None:
    record = env.add()
    env.repo.delete(record.id)
    env.run(record.id)
    assert env.storage.downloads == []
    assert env.repo.chunks == {}


def test_document_not_pending_is_not_reindexed(env: Env) -> None:
    record = env.add()
    env.repo._set(record.id, status="ready")
    env.run(record.id)
    assert env.storage.downloads == []


def test_delete_during_indexing_before_download(env: Env) -> None:
    record = env.add()
    original_claim = env.repo.claim_pending

    def claim_then_user_deletes(document_id: UUID) -> DocumentRecord | None:
        claimed = original_claim(document_id)
        env.storage.delete(record.storage_path)
        env.repo.delete(record.id)
        return claimed

    env.repo.claim_pending = claim_then_user_deletes  # type: ignore[method-assign]
    env.run(record.id)
    assert record.id not in env.repo.rows
    assert env.repo.chunks == {}


def test_delete_during_indexing_before_save_writes_nothing(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    record = env.add()
    env.embedder.on_embed = lambda: env.repo.delete(record.id)
    env.run(record.id)
    assert record.id not in env.repo.rows
    assert env.repo.chunks == {}
    assert any("deleted during indexing" in r.getMessage() for r in caplog.records)


def test_save_seeing_ready_after_lost_reply_counts_as_success(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    record = env.add()

    def earlier_attempt_committed() -> None:
        env.repo._set(record.id, status="ready")

    env.repo.before_save = earlier_attempt_committed
    env.run(record.id)
    assert env.repo.rows[record.id].status == "ready"
    messages = [r.getMessage() for r in caplog.records]
    assert any(f"document {record.id} ready" in m for m in messages)
    assert not any("deleted during indexing" in m for m in messages)


def _break_download(env: Env, record: DocumentRecord) -> None:
    env.storage.objects.pop(record.storage_path)


def _corrupt_pdf(env: Env, record: DocumentRecord) -> None:
    env.repo._set(record.id, mime_type=MIME_TYPES["pdf"])
    env.storage.objects[record.storage_path] = b"%PDF-1.7 " + DETAIL.encode()


def _no_model_tokens(env: Env, record: DocumentRecord) -> None:
    env.storage.objects[record.storage_path] = "​​​".encode()


def _blank(env: Env, record: DocumentRecord) -> None:
    env.storage.objects[record.storage_path] = b"   \n\n  "


def _oversize(env: Env, record: DocumentRecord) -> None:
    env.storage.objects[record.storage_path] = b"a" * (env.settings.max_file_size_mb * MIB + 1)


def _too_many_chunks(env: Env, record: DocumentRecord) -> None:
    env.storage.objects[record.storage_path] = (
        "word " * 70_000
    ).encode()  # over 1000 chunks at 64 tokens


def _tokenizer_load(env: Env, record: DocumentRecord) -> None:
    env.embedder.fail_tokenizer = True


def _embed(env: Env, record: DocumentRecord) -> None:
    env.embedder.fail_embed = True


def _embed_count(env: Env, record: DocumentRecord) -> None:
    env.embedder.wrong_count = True


def _save(env: Env, record: DocumentRecord) -> None:
    env.repo.fail.add("save")


@pytest.mark.parametrize(
    ("break_step", "message"),
    [
        (_break_download, GENERIC_FAILURE),
        (_corrupt_pdf, UNREADABLE),
        (_no_model_tokens, NO_TEXT),
        (_blank, NO_TEXT),
        (_oversize, "The file exceeds the 5 MB limit."),
        (_too_many_chunks, TOO_LONG),
        (_tokenizer_load, GENERIC_FAILURE),
        (_embed, GENERIC_FAILURE),
        (_embed_count, GENERIC_FAILURE),
        (_save, GENERIC_FAILURE),
    ],
)
def test_failure_at_each_step_marks_failed_without_chunks(
    env: Env,
    caplog: pytest.LogCaptureFixture,
    break_step: Callable[[Env, DocumentRecord], None],
    message: str,
) -> None:
    record = env.add()
    break_step(env, record)
    env.run(record.id)
    row = env.repo.rows[record.id]
    assert row.status == "failed"
    assert row.error_message == message
    assert DETAIL not in (row.error_message or "")
    assert env.repo.chunks == {}
    assert caplog.records  # the detail went to the logs


def test_secret_details_are_logged(env: Env, caplog: pytest.LogCaptureFixture) -> None:
    record = env.add()
    env.embedder.fail_embed = True
    env.run(record.id)
    assert DETAIL in caplog.text


def test_chunk_cap_is_configurable() -> None:
    env = Env(max_chunks_per_document=1)
    record = env.add()
    env.run(record.id)
    assert env.repo.rows[record.id].error_message == TOO_LONG


def test_claim_failure_marks_failed(env: Env) -> None:
    record = env.add()
    env.repo.fail.add("claim")
    env.run(record.id)
    assert env.repo.rows[record.id].status == "failed"
    assert env.repo.rows[record.id].error_message == GENERIC_FAILURE


def test_mark_failed_failure_is_logged_not_raised(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    record = env.add()
    env.embedder.fail_embed = True
    env.repo.fail.add("mark_failed")
    env.run(record.id)  # must not raise
    assert env.repo.rows[record.id].status == "indexing"  # left for startup recovery
    assert any("could not mark" in r.getMessage() for r in caplog.records)


# --- startup recovery -----------------------------------------------------------


def test_recovery_fails_pending_and_indexing_rows_only(env: Env) -> None:
    pending, indexing, ready, failed = (
        env.repo.add(s) for s in ("pending", "indexing", "ready", "failed")
    )
    recover_interrupted(env.repo)
    assert env.repo.rows[pending.id].status == "failed"
    assert env.repo.rows[indexing.id].status == "failed"
    assert env.repo.rows[pending.id].error_message == INTERRUPTED
    assert env.repo.rows[ready.id].status == "ready"
    assert env.repo.rows[failed.id].error_message is None


def test_recovery_database_error_is_logged_not_raised(
    env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.repo.fail.add("recover")
    recover_interrupted(env.repo)
    assert any("startup recovery failed" in r.getMessage() for r in caplog.records)
    assert DETAIL not in caplog.text  # only the exception type is logged


# --- worker -----------------------------------------------------------------------


def test_worker_indexes_in_order_and_survives_errors() -> None:
    done: list[UUID] = []
    finished = threading.Event()
    ids = [uuid.uuid4() for _ in range(3)]

    def index(document_id: UUID) -> None:
        done.append(document_id)
        if document_id == ids[0]:
            raise RuntimeError("boom")
        if document_id == ids[-1]:
            finished.set()

    worker = IndexingWorker(index)
    worker.start()
    for doc_id in ids:
        worker.enqueue(doc_id)
    assert finished.wait(5)
    worker.stop(timeout=5)
    assert done == ids


def test_stop_skips_queued_documents() -> None:
    started, release = threading.Event(), threading.Event()
    done: list[UUID] = []
    ids = [uuid.uuid4() for _ in range(3)]

    def index(document_id: UUID) -> None:
        started.set()
        release.wait(5)
        done.append(document_id)

    worker = IndexingWorker(index)
    worker.start()
    for doc_id in ids:
        worker.enqueue(doc_id)
    assert started.wait(5)
    threading.Timer(0.1, release.set).start()
    worker.stop(timeout=5)  # finishes the current document, then stops
    assert done == [ids[0]]


def test_stop_without_start_is_safe() -> None:
    IndexingWorker(lambda _: None).stop(timeout=1)
