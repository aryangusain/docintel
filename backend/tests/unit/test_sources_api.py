import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.documents import get_document_repository, get_file_storage
from app.api.sources import GAP_SEPARATOR, split_context
from app.core.config import Settings, get_settings
from app.core.documents import ContextChunk, DocumentRecord

USER_A = uuid.uuid4()
USER_B = uuid.uuid4()
SIGNED = "https://example.supabase.co/storage/v1/object/sign/documents/p.pdf?token=SECRET123"


def record(user: UUID, mime: str = "application/pdf", status: str = "ready") -> DocumentRecord:
    now = datetime.now(UTC)
    return DocumentRecord(
        id=uuid.uuid4(),
        user_id=user,
        filename="manual.pdf",
        mime_type=mime,
        size_bytes=10,
        page_count=3,
        storage_path=f"{user}/file.pdf",
        content_hash="0" * 64,
        status=status,  # type: ignore[arg-type]
        error_message=None,
        created_at=now,
        updated_at=now,
    )


def ctx(index: int, start: int, text: str) -> ContextChunk:
    return ContextChunk(
        chunk_id=uuid.uuid4(),
        chunk_index=index,
        char_start=start,
        char_end=start + len(text),
        text=text,
    )


class FakeRepository:
    """Filters by user like the SQL: another user's rows are invisible."""

    def __init__(self) -> None:
        self.docs: dict[UUID, DocumentRecord] = {}
        self.chunks: dict[UUID, list[ContextChunk]] = {}  # document id -> rows

    def get_for_user(self, user_id: UUID, document_id: UUID) -> DocumentRecord | None:
        doc = self.docs.get(document_id)
        return doc if doc is not None and doc.user_id == user_id else None

    def chunk_context(self, user_id: UUID, document_id: UUID, chunk_id: UUID) -> list[ContextChunk]:
        if self.get_for_user(user_id, document_id) is None:
            return []
        rows = self.chunks.get(document_id, [])
        cited = next((r for r in rows if r.chunk_id == chunk_id), None)
        if cited is None:
            return []
        return [r for r in rows if abs(r.chunk_index - cited.chunk_index) <= 1]


class FakeStorage:
    def __init__(self) -> None:
        self.signed: list[tuple[str, int]] = []

    def signed_url(self, path: str, expires_in: int) -> str:
        self.signed.append((path, expires_in))
        return SIGNED


class Env:
    def __init__(self) -> None:
        self.settings = Settings(_env_file=None)  # type: ignore[call-arg]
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
    yield TestClient(app)


# --- signed URL ----------------------------------------------------------------------------


def test_pdf_gets_a_short_lived_url_that_is_never_cached_or_logged(
    client: TestClient, env: Env, caplog: pytest.LogCaptureFixture
) -> None:
    doc = record(USER_A)
    env.repo.docs[doc.id] = doc
    with caplog.at_level(logging.DEBUG):
        resp = client.get(f"/api/documents/{doc.id}/source-url")
    assert resp.status_code == 200
    assert resp.json() == {"url": SIGNED, "expires_in": 300}
    assert resp.headers["cache-control"] == "no-store"
    assert env.storage.signed == [(doc.storage_path, 300)]
    assert "SECRET123" not in caplog.text and "object/sign" not in caplog.text


@pytest.mark.parametrize("case", ["unknown", "other_user", "deleted", "docx", "txt", "not_ready"])
def test_url_is_an_identical_404_otherwise(client: TestClient, env: Env, case: str) -> None:
    mime = {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "txt": "text/plain",
    }.get(case, "application/pdf")
    doc = record(
        USER_B if case == "other_user" else USER_A,
        mime,
        "indexing" if case == "not_ready" else "ready",
    )
    if case not in ("unknown", "deleted"):
        env.repo.docs[doc.id] = doc
    resp = client.get(f"/api/documents/{doc.id}/source-url")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Document not found."}
    assert env.storage.signed == []


# --- chunk context -------------------------------------------------------------------------


def test_context_returns_three_strings_without_overlap(client: TestClient, env: Env) -> None:
    doc = record(USER_A, "text/plain")
    env.repo.docs[doc.id] = doc
    full = "Alpha beta gamma. Delta epsilon zeta. Eta theta iota."
    prev, cited, nxt = ctx(0, 0, full[0:25]), ctx(1, 18, full[18:41]), ctx(2, 35, full[35:])
    env.repo.chunks[doc.id] = [prev, cited, nxt]
    resp = client.get(f"/api/documents/{doc.id}/chunks/{cited.chunk_id}/context")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"before": full[:18], "highlight": full[18:41], "after": full[41:]}
    assert body["before"] + body["highlight"] + body["after"] == full


@pytest.mark.parametrize("case", ["other_user", "deleted", "unknown_chunk", "other_document"])
def test_context_is_404_otherwise(client: TestClient, env: Env, case: str) -> None:
    doc = record(USER_B if case == "other_user" else USER_A, "text/plain")
    other = record(USER_A, "text/plain")
    cited = ctx(0, 0, "text")
    if case != "deleted":
        env.repo.docs[doc.id] = doc
        env.repo.docs[other.id] = other
        env.repo.chunks[other.id if case == "other_document" else doc.id] = [cited]
    chunk_id = uuid.uuid4() if case == "unknown_chunk" else cited.chunk_id
    resp = client.get(f"/api/documents/{doc.id}/chunks/{chunk_id}/context")
    assert resp.status_code == 404 and resp.json() == {"detail": "Document not found."}


def test_malformed_ids_are_422(client: TestClient) -> None:
    assert client.get("/api/documents/x/source-url").status_code == 422
    assert client.get(f"/api/documents/{uuid.uuid4()}/chunks/x/context").status_code == 422


# --- split_context -------------------------------------------------------------------------


def test_first_and_last_chunks_have_no_neighbor_text() -> None:
    only = ctx(0, 0, "Only chunk.")
    assert split_context([only], only.chunk_id) == ("", "Only chunk.", "")


def test_gaps_between_neighbors_are_a_blank_line() -> None:
    # Sections are separate in the stored text (e.g. pages joined by a blank line).
    prev, cited, nxt = ctx(0, 0, "Page one ends"), ctx(1, 15, "Page two"), ctx(2, 25, "Page three")
    assert split_context([prev, cited, nxt], cited.chunk_id) == (
        "Page one ends" + GAP_SEPARATOR,
        "Page two",
        GAP_SEPARATOR + "Page three",
    )


def test_touching_neighbors_are_joined_exactly() -> None:
    prev, cited, nxt = ctx(4, 0, "word"), ctx(5, 4, "play"), ctx(6, 8, "ground")
    assert split_context([prev, cited, nxt], cited.chunk_id) == ("word", "play", "ground")


def test_inconsistent_offsets_are_clamped_and_never_fail() -> None:
    prev, cited = ctx(0, 50, "later start"), ctx(1, 10, "cited")
    nxt = ctx(2, 0, "starts before the cited chunk ends")
    # prev starts after the cited chunk: nothing of it comes before; nxt overlaps by 15 chars.
    assert split_context([prev, cited, nxt], cited.chunk_id) == ("", "cited", nxt.text[15:])


def test_missing_cited_chunk_is_none() -> None:
    assert split_context([ctx(0, 0, "a")], uuid.uuid4()) is None


def test_unicode_is_cut_by_code_points_on_the_server() -> None:
    full = "😀 emoji é then more text"
    prev, cited = ctx(0, 0, full[:10]), ctx(1, 6, full[6:])
    before, highlight, _ = split_context([prev, cited], cited.chunk_id)  # type: ignore[misc]
    assert before + highlight == full
