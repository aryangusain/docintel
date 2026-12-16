"""Index a small document, ask about it through the API, check the citation.

The default test uses a fake LLM; the variant marked ``gemini`` calls the real API and runs
only with ``pytest -m gemini``. Restores the test user's usage row and removes the document.
"""

import json
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.query import get_llm, get_retriever, get_usage_repository
from app.core.config import Settings, get_settings
from app.core.documents import DocumentRecord
from app.core.llm import LLM, StreamEnd
from app.db.documents import PostgresDocumentRepository
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import FastEmbedReranker
from app.generation.gemini import GeminiLLM
from app.retrieval.hybrid import HybridRetriever

pytestmark = pytest.mark.integration

QUESTION = "How often is the Zephyr pump serviced?"


class FakeLLM:
    async def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        assert "Zephyr pump is serviced every 37 days" in prompt  # the chunk reached the prompt
        yield "Every 37 days [1]."
        yield StreamEnd(truncated=False)


def ask(
    settings: Settings,
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    user_id: UUID,
    llm: LLM,
    monkeypatch: pytest.MonkeyPatch,
    document_ids: list[UUID],
) -> list[tuple[str, dict[str, Any]]]:
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=user_id, email=None
    )
    app.dependency_overrides[get_retriever] = lambda: HybridRetriever(
        embedder, repo, FastEmbedReranker(settings.reranker_model, 1, None)
    )
    app.dependency_overrides[get_usage_repository] = lambda: repo
    app.dependency_overrides[get_llm] = lambda: llm
    resp = TestClient(app).post(
        "/api/query",
        json={"question": QUESTION, "document_ids": [str(d) for d in document_ids]},
    )
    assert resp.status_code == 200, resp.text
    out = []
    for block in resp.text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n"))
        out.append((fields["event"], json.loads(fields["data"])))
    return out


def check_citation(events: list[tuple[str, dict[str, Any]]], document: DocumentRecord) -> str:
    kind, done = events[-1]
    assert kind == "done", events[-1]
    answer = "".join(data["text"] for event, data in events if event == "token")
    assert done["citations"], answer
    first = done["citations"][0]
    assert first["document_id"] == str(document.id)
    assert first["filename"] == "pump-manual.txt"
    assert "Zephyr" in first["snippet"]
    assert first["char_end"] > first["char_start"] >= 0
    assert len(first["snippet"]) == first["char_end"] - first["char_start"]
    return answer


def test_ask_about_an_indexed_document(
    settings: Settings,
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    document: DocumentRecord,
    user_id: UUID,
    fresh_usage: date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events = ask(settings, repo, embedder, user_id, FakeLLM(), monkeypatch, [document.id])
    assert check_citation(events, document) == "Every 37 days [1]."
    with repo._transaction() as conn:
        row = conn.execute(
            "select query_count from public.usage where user_id = %s and usage_date = %s",
            (user_id, fresh_usage),
        ).fetchone()
    assert row == (1,)


@pytest.mark.gemini
def test_ask_with_real_gemini(
    settings: Settings,
    repo: PostgresDocumentRepository,
    embedder: FastEmbedEmbedder,
    document: DocumentRecord,
    user_id: UUID,
    fresh_usage: date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # shortcut: the client is not aclose()d; it lives on TestClient's own event loop, and the
    # process exits right after. The app closes it in lifespan.
    llm = GeminiLLM(settings)
    events = ask(settings, repo, embedder, user_id, llm, monkeypatch, [document.id])
    answer = check_citation(events, document)
    print(f"\nanswer={answer!r}")
    assert "37" in answer
