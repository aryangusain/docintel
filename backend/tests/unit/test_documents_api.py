import logging
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.documents import get_document_repository, get_file_storage, get_indexer
from app.core.config import Settings, get_settings
from app.core.documents import DocumentRecord, InsertResult, NewDocument
from app.core.errors import (
    DocumentLimitError,
    DuplicateDocumentError,
    RepositoryUnavailableError,
    StorageUnavailableError,
)
from app.ingestion.validate import MIB, sha256_hex

USER_A = uuid.uuid4()
USER_B = uuid.uuid4()
TEXT = b"Some plain text document.\n"


class FakeRepository:
    """In-memory repository following the same duplicate/limit rules as the SQL."""

    def __init__(self) -> None:
        self.rows: dict[UUID, DocumentRecord] = {}
        self.unavailable = False
        self.fail_delete = False

    def insert_pending(self, doc: NewDocument, max_docs: int) -> InsertResult:
        if self.unavailable:
            raise RepositoryUnavailableError("QueryCanceled")
        rows = dict(self.rows)  # all-or-nothing, like the transaction
        replaced: str | None = None
        for row in list(rows.values()):
            if row.user_id == doc.user_id and row.content_hash == doc.content_hash:
                if row.status != "failed":
                    raise DuplicateDocumentError(row.id)
                replaced = row.storage_path
                del rows[row.id]
        if sum(r.user_id == doc.user_id for r in rows.values()) >= max_docs:
            raise DocumentLimitError("Document limit reached.")
        now = datetime.now(UTC)
        record = DocumentRecord(
            **doc.model_dump(), status="pending", error_message=None, created_at=now, updated_at=now
        )
        rows[record.id] = record
        self.rows = rows
        return InsertResult(record=record, replaced_storage_path=replaced)

    def list_for_user(self, user_id: UUID) -> list[DocumentRecord]:
        return [r for r in self.rows.values() if r.user_id == user_id]

    def get_for_user(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None:
        row = self.rows.get(document_id)
        return row if row is not None and row.user_id == user_id else None

    def delete(self, user_id: UUID, document_id: UUID) -> None:
        if self.fail_delete:
            raise RepositoryUnavailableError("OperationalError")
        row = self.rows.get(document_id)
        if row is not None and row.user_id == user_id:
            del self.rows[document_id]

    def add(self, user_id: UUID, content: bytes, status: str, path: str) -> DocumentRecord:
        now = datetime.now(UTC)
        record = DocumentRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            filename="old.txt",
            mime_type="text/plain",
            size_bytes=len(content),
            page_count=None,
            storage_path=path,
            content_hash=sha256_hex(content),
            status=status,  # type: ignore[arg-type]
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        self.rows[record.id] = record
        return record


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail_upload = False
        self.upload_lands_before_failing = False
        self.fail_delete = False

    def upload(self, path: str, data: bytes, content_type: str) -> None:
        if self.fail_upload:
            if self.upload_lands_before_failing:
                self.objects[path] = data
            raise StorageUnavailableError("storage POST failed: status 503")
        self.objects[path] = data

    def delete(self, path: str) -> None:
        if self.fail_delete:
            raise StorageUnavailableError("storage DELETE failed: status 503")
        self.objects.pop(path, None)


class FakeIndexer:
    def __init__(self) -> None:
        self.queued: list[UUID] = []

    def enqueue(self, document_id: UUID) -> None:
        self.queued.append(document_id)


class Env:
    def __init__(self) -> None:
        self.indexer = FakeIndexer()
        self.settings = Settings(_env_file=None, gemini_model="test-model", max_file_size_mb=1)  # type: ignore[call-arg]
        self.repo = FakeRepository()
        self.storage = FakeStorage()
        self.user = USER_A


@pytest.fixture
def env() -> Env:
    return Env()


@pytest.fixture
def client(env: Env, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(main_module, "get_settings", lambda: env.settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: env.settings
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=env.user, email=None
    )
    app.dependency_overrides[get_document_repository] = lambda: env.repo
    app.dependency_overrides[get_file_storage] = lambda: env.storage
    app.dependency_overrides[get_indexer] = lambda: env.indexer
    yield TestClient(app)


def upload(client: TestClient, content: bytes = TEXT, name: str = "notes.txt") -> Any:
    return client.post("/api/documents", files={"file": (name, content, "application/pdf")})


# --- auth ---------------------------------------------------------------------


def test_upload_without_token_is_401(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "get_settings", lambda: env.settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: env.settings
    client = TestClient(app)
    assert upload(client).status_code == 401
    assert client.get("/api/documents").status_code == 401
    assert client.delete(f"/api/documents/{uuid.uuid4()}").status_code == 401


# --- upload -------------------------------------------------------------------


def test_happy_path(client: TestClient, env: Env) -> None:
    resp = upload(client, name="../../My Notes.txt")
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "pending"
    assert body["filename"] == "My Notes.txt"
    assert body["mime_type"] == "text/plain"  # detected, not the client's application/pdf
    assert body["size_bytes"] == len(TEXT)
    assert body["page_count"] is None
    assert "storage_path" not in body
    assert "content_hash" not in body

    (row,) = env.repo.rows.values()
    assert str(row.id) == body["id"]
    assert row.user_id == USER_A
    assert row.content_hash == sha256_hex(TEXT)
    uuid_re = r"[0-9a-f-]{36}"
    assert re.fullmatch(rf"{USER_A}/{row.id}/{uuid_re}\.txt", row.storage_path)
    assert "Notes" not in row.storage_path
    assert env.storage.objects == {row.storage_path: TEXT}
    assert env.indexer.queued == [row.id]  # queued for background indexing


def test_oversize_upload_is_413(client: TestClient, env: Env) -> None:
    resp = upload(client, content=b"a" * (MIB + 1))
    assert resp.status_code == 413
    assert env.repo.rows == {}
    assert env.storage.objects == {}


def test_unsupported_type_is_415(client: TestClient) -> None:
    resp = upload(client, content=b"MZ\x00\x00binary", name="x.pdf")
    assert resp.status_code == 415
    assert "detail" in resp.json()


def test_empty_file_is_422(client: TestClient) -> None:
    assert upload(client, content=b"").status_code == 422


def test_duplicate_is_409_with_existing_id(client: TestClient, env: Env) -> None:
    first = upload(client).json()
    resp = upload(client, name="renamed.txt")
    assert resp.status_code == 409
    assert resp.json()["document_id"] == first["id"]
    assert env.indexer.queued == [UUID(first["id"])]
    assert len(env.repo.rows) == 1
    assert len(env.storage.objects) == 1


def test_same_file_for_another_user_is_not_duplicate(client: TestClient, env: Env) -> None:
    assert upload(client).status_code == 201
    env.user = USER_B
    assert upload(client).status_code == 201


def test_failed_duplicate_is_replaced(client: TestClient, env: Env) -> None:
    old = env.repo.add(USER_A, TEXT, "failed", f"{USER_A}/old/old.txt")
    env.storage.objects[old.storage_path] = TEXT

    resp = upload(client)
    assert resp.status_code == 201
    assert old.id not in env.repo.rows
    assert old.storage_path not in env.storage.objects
    (row,) = env.repo.rows.values()
    assert env.storage.objects == {row.storage_path: TEXT}


def test_limit_reached_is_403(client: TestClient, env: Env) -> None:
    for i in range(env.settings.max_docs_per_user):
        env.repo.add(USER_A, f"doc {i}".encode(), "failed" if i == 0 else "ready", f"p{i}")
    resp = upload(client)
    assert resp.status_code == 403
    assert len(env.repo.rows) == env.settings.max_docs_per_user
    assert env.storage.objects == {}


def test_storage_failure_removes_row_and_object(client: TestClient, env: Env) -> None:
    env.storage.fail_upload = True
    env.storage.upload_lands_before_failing = True
    resp = upload(client)
    assert resp.status_code == 503
    assert env.repo.rows == {}
    assert env.storage.objects == {}
    assert env.indexer.queued == []


def test_storage_failure_still_deletes_replaced_object(client: TestClient, env: Env) -> None:
    old = env.repo.add(USER_A, TEXT, "failed", f"{USER_A}/old/old.txt")
    env.storage.objects[old.storage_path] = TEXT
    env.storage.fail_upload = True

    resp = upload(client)
    assert resp.status_code == 503
    assert env.repo.rows == {}
    assert env.storage.objects == {}


def test_cleanup_failures_are_logged_at_error(
    client: TestClient, env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    env.storage.fail_upload = True
    env.storage.fail_delete = True
    env.repo.fail_delete = True
    with caplog.at_level(logging.ERROR, logger="app.ingestion.upload"):
        resp = upload(client)
    assert resp.status_code == 503
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("orphaned storage object" in r.getMessage() for r in errors)
    assert any("left without a file" in r.getMessage() for r in errors)
    assert TEXT.decode() not in caplog.text


def test_repository_unavailable_is_503(client: TestClient, env: Env) -> None:
    env.repo.unavailable = True
    resp = upload(client)
    assert resp.status_code == 503
    assert "QueryCanceled" not in resp.text
    assert env.storage.objects == {}


def test_unconfigured_backends_are_503(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "get_settings", lambda: env.settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: env.settings
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=USER_A, email=None
    )
    client = TestClient(app)  # no lifespan: app.state has no repository or storage
    assert client.get("/api/documents").status_code == 503
    assert upload(client).status_code == 503


# --- list ---------------------------------------------------------------------


def test_list_only_shows_callers_documents(client: TestClient, env: Env) -> None:
    a_doc = upload(client, content=b"user a text\n").json()
    env.user = USER_B
    b_doc = upload(client, content=b"user b text\n").json()

    b_list = client.get("/api/documents").json()
    assert [d["id"] for d in b_list] == [b_doc["id"]]
    env.user = USER_A
    a_list = client.get("/api/documents").json()
    assert [d["id"] for d in a_list] == [a_doc["id"]]
    assert all("storage_path" not in d and "content_hash" not in d for d in a_list)


# --- delete -------------------------------------------------------------------


def delete(client: TestClient, document_id: object) -> Any:
    return client.delete(f"/api/documents/{document_id}")


@pytest.mark.parametrize("status", ["pending", "indexing", "ready", "failed"])
def test_delete_removes_row_and_object(client: TestClient, env: Env, status: str) -> None:
    row = env.repo.add(USER_A, TEXT, status, f"{USER_A}/{status}/doc.txt")
    env.storage.objects[row.storage_path] = TEXT
    resp = delete(client, row.id)
    assert resp.status_code == 204
    assert resp.content == b""
    assert env.repo.rows == {}
    assert env.storage.objects == {}


def test_delete_unknown_id_is_404(client: TestClient) -> None:
    resp = delete(client, uuid.uuid4())
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Document not found."}


def test_delete_other_users_document_is_identical_404(client: TestClient, env: Env) -> None:
    b_doc = env.repo.add(USER_B, TEXT, "ready", f"{USER_B}/x/x.txt")
    env.storage.objects[b_doc.storage_path] = TEXT

    unknown = delete(client, uuid.uuid4())
    other = delete(client, b_doc.id)
    assert other.status_code == unknown.status_code == 404
    assert other.content == unknown.content
    assert b_doc.id in env.repo.rows
    assert env.storage.objects == {b_doc.storage_path: TEXT}


def test_delete_malformed_id_is_422(client: TestClient) -> None:
    assert delete(client, "not-a-uuid").status_code == 422


def test_delete_storage_failure_is_503_and_keeps_row(client: TestClient, env: Env) -> None:
    doc = upload(client).json()
    env.storage.fail_delete = True
    assert delete(client, doc["id"]).status_code == 503
    assert UUID(doc["id"]) in env.repo.rows
    assert len(env.storage.objects) == 1

    env.storage.fail_delete = False
    assert delete(client, doc["id"]).status_code == 204
    assert env.repo.rows == {}
    assert env.storage.objects == {}


def test_delete_row_failure_is_503_then_retry_works(client: TestClient, env: Env) -> None:
    doc = upload(client).json()
    env.repo.fail_delete = True
    assert delete(client, doc["id"]).status_code == 503
    assert UUID(doc["id"]) in env.repo.rows
    assert env.storage.objects == {}

    env.repo.fail_delete = False
    assert delete(client, doc["id"]).status_code == 204
    assert env.repo.rows == {}


def test_delete_pending_row_without_object_is_204(client: TestClient, env: Env) -> None:
    row = env.repo.add(USER_A, TEXT, "pending", f"{USER_A}/never/uploaded.txt")
    assert delete(client, row.id).status_code == 204
    assert env.repo.rows == {}


def test_delete_frees_a_slot_in_the_limit(client: TestClient, env: Env) -> None:
    rows = [
        env.repo.add(USER_A, f"doc {i}".encode(), "ready", f"p{i}")
        for i in range(env.settings.max_docs_per_user)
    ]
    assert upload(client).status_code == 403
    assert delete(client, rows[0].id).status_code == 204
    assert upload(client).status_code == 201


def test_deleted_file_can_be_uploaded_again(client: TestClient, env: Env) -> None:
    first = upload(client).json()
    assert delete(client, first["id"]).status_code == 204
    second = upload(client)
    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
