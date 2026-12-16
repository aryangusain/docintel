import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.main as main_module
from app.api.auth import AuthenticatedUser, get_current_user
from app.api.query import get_retriever, get_usage_repository
from app.core.config import RetrievalConfig, Settings, get_settings
from app.core.llm import StreamEnd
from app.core.retrieval import (
    RetrievalFilters,
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
    TraceItem,
)
from app.generation.answer import answer_events

USER_A = uuid.uuid4()
QUESTION = "How often is the pump serviced?"
DOC_TEXT = "The pump is serviced every 37 days."
PATH = "/api/playground/retrieve"


def chunk(text: str = DOC_TEXT) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="manual.pdf",
        page_number=4,
        section="Maintenance",
        char_start=0,
        char_end=len(text),
        text=text,
        token_count=10,
    )


def items(chunks: list[RetrievedChunk], scores: list[float | None]) -> list[TraceItem]:
    return [
        TraceItem(chunk_id=c.chunk_id, rank=i + 1, score=s)
        for i, (c, s) in enumerate(zip(chunks, scores, strict=True))
    ]


class FakeRetriever:
    """Dense finds A, B; keyword finds B, C; D is a candidate the trace never names."""

    def __init__(self) -> None:
        self.a, self.b, self.c, self.d = (chunk(f"{DOC_TEXT} {n}") for n in "abcd")
        self.calls: list[tuple[UUID, str, RetrievalConfig, RetrievalFilters]] = []
        self.rerank: StageTrace | None = None  # None: a rerank stage with logits 2.0, 1.0
        self.final: list[RetrievedChunk] | None = None

    def retrieve(
        self, user_id: UUID, question: str, config: RetrievalConfig, filters: RetrievalFilters
    ) -> RetrievalResult:
        self.calls.append((user_id, question, config, filters))
        a, b, c = self.a, self.b, self.c
        final = [b, a] if self.final is None else self.final
        rerank = self.rerank or StageTrace(
            stage="rerank", status="ok", ms=3.0, items=items([b, a], [2.0, 1.0])
        )
        stages = [
            StageTrace(stage="dense", status="ok", ms=None, items=items([a, b], [0.9, 0.8])),
            StageTrace(stage="keyword", status="ok", ms=None, items=items([b, c], [0.5, 0.1])),
            StageTrace(stage="fusion", status="ok", ms=0.1, items=items([b, a, c], [0.03] * 3)),
            rerank,
            StageTrace(
                stage="budget", status="ok", ms=0.1, items=items(final, [None] * len(final))
            ),
        ]
        trace = RetrievalTrace(embed_ms=1.5, search_ms=2.5, total_ms=9.0, stages=stages)
        return RetrievalResult(chunks=final, trace=trace, candidates=[a, b, c, self.d])


class FakeUsage:
    def __init__(self) -> None:
        self.allow = True
        self.calls: list[tuple[UUID, int]] = []

    def consume_query(self, user_id: UUID, limit: int) -> bool:
        self.calls.append((user_id, limit))
        return self.allow


class Env:
    def __init__(self) -> None:
        self.settings = Settings(_env_file=None, daily_query_quota=7)  # type: ignore[call-arg]
        self.retriever = FakeRetriever()
        self.usage = FakeUsage()


@pytest.fixture
def env() -> Env:
    return Env()


def make_app(env: Env, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setattr(main_module, "get_settings", lambda: env.settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: env.settings
    app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
        user_id=USER_A, email=None
    )
    app.dependency_overrides[get_retriever] = lambda: env.retriever
    app.dependency_overrides[get_usage_repository] = lambda: env.usage
    # get_llm is not overridden and no LLM is configured: the playground must not need one.
    return app


@pytest.fixture
def client(env: Env, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    return TestClient(make_app(env, monkeypatch))


def test_trace_uses_the_token_user_and_needs_no_llm(client: TestClient, env: Env) -> None:
    doc = str(uuid.uuid4())
    res = client.post(
        PATH,
        json={
            "question": f"  {QUESTION} ",
            "document_ids": [doc],
            "retrieval": {"use_rerank": False, "final_context_chunks": 3},
        },
    )
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    ((user_id, question, config, filters),) = env.retriever.calls
    assert user_id == USER_A and question == QUESTION
    assert config.use_rerank is False and config.final_context_chunks == 3
    assert filters.document_ids == [UUID(doc)]
    body = res.json()
    assert body["config"]["use_rerank"] is False  # the effective config is returned
    assert [s["stage"] for s in body["stages"]] == [
        "dense",
        "keyword",
        "fusion",
        "rerank",
        "budget",
    ]
    assert (body["embed_ms"], body["search_ms"], body["total_ms"]) == (1.5, 2.5, 9.0)


def test_client_cannot_send_a_user_id(client: TestClient, env: Env) -> None:
    res = client.post(PATH, json={"question": QUESTION, "user_id": str(uuid.uuid4())})
    assert res.status_code == 422
    assert env.usage.calls == [] and env.retriever.calls == []


def test_chunks_cover_exactly_the_trace_ids(client: TestClient, env: Env) -> None:
    body = client.post(PATH, json={"question": QUESTION}).json()
    r = env.retriever
    assert set(body["chunks"]) == {str(c.chunk_id) for c in (r.a, r.b, r.c)}  # not D
    assert body["chunks"][str(r.a.chunk_id)] == {
        "filename": "manual.pdf",
        "page_number": 4,
        "section": "Maintenance",
        "text": r.a.text,
        "token_count": 10,
    }


def test_quota_is_consumed_before_retrieval(client: TestClient, env: Env) -> None:
    assert client.post(PATH, json={"question": QUESTION}).status_code == 200
    assert env.usage.calls == [(USER_A, 7)]


def test_exhausted_quota_is_429_without_retrieval(client: TestClient, env: Env) -> None:
    env.usage.allow = False
    res = client.post(PATH, json={"question": QUESTION})
    assert res.status_code == 429
    assert env.retriever.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"question": ""},
        {"question": QUESTION, "retrieval": {"final_context_chunks": 99}},
        {"question": QUESTION, "retrieval": {"use_keyword": False}},  # use_rrf needs keyword
        {"question": QUESTION, "retrieval": {"abstain_score_threshold": 100.0}},
        {"question": QUESTION, "retrieval": {"dense_candidates": "5"}},
    ],
)
def test_invalid_body_is_422_and_costs_no_quota(
    client: TestClient, env: Env, body: dict[str, Any]
) -> None:
    res = client.post(PATH, json=body)
    assert res.status_code == 422
    assert env.usage.calls == [] and env.retriever.calls == []


def test_oversized_body_is_413(client: TestClient, env: Env) -> None:
    res = client.post(PATH, content=b"x" * (32 * 1024 + 1))
    assert res.status_code == 413
    assert env.usage.calls == []


def test_log_has_counts_but_no_question_or_text(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        client.post(PATH, json={"question": QUESTION})
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "playground" in logs and "chunks=3" in logs
    assert QUESTION not in logs and DOC_TEXT not in logs


class NeverLLM:
    """Records whether answer_events would have called the model."""

    def __init__(self) -> None:
        self.called = False

    async def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        self.called = True
        yield "Every 37 days [1]."
        yield StreamEnd(False)


async def answer_refuses(chunks: list[RetrievedChunk], top: float | None, threshold: float) -> bool:
    llm = NeverLLM()
    events = [
        e async for e in answer_events(QUESTION, chunks, llm, top_score=top, threshold=threshold)
    ]
    refused = events[-1].data.get("abstain") == "no_match"
    assert refused != llm.called
    return refused


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("below_threshold", True),
        ("at_threshold", False),
        ("rerank_skipped", False),  # no logit: only "no chunks" refuses
        ("rerank_failed", False),
        ("rerank_skipped_no_chunks", True),
        ("rerank_failed_no_chunks", True),
    ],
)
async def test_would_abstain_matches_answer_events(
    env: Env, monkeypatch: pytest.MonkeyPatch, case: str, expected: bool
) -> None:
    r = env.retriever
    threshold = env.settings.retrieval_defaults().abstain_score_threshold
    if case == "below_threshold":
        logits: list[float | None] = [threshold - 0.5, threshold - 1.0]
        r.rerank = StageTrace(stage="rerank", status="ok", ms=1.0, items=items([r.b, r.a], logits))
    elif case == "at_threshold":
        logits = [threshold, threshold - 1.0]
        r.rerank = StageTrace(stage="rerank", status="ok", ms=1.0, items=items([r.b, r.a], logits))
    elif case.startswith("rerank_skipped"):
        r.rerank = StageTrace(stage="rerank", status="skipped", ms=0.0, items=items([r.b], [None]))
    else:
        r.rerank = StageTrace(
            stage="rerank", status="failed", reason="busy", ms=0.0, items=items([r.b], [None])
        )
    if case.endswith("no_chunks"):
        r.final = []

    body = TestClient(make_app(env, monkeypatch)).post(PATH, json={"question": QUESTION}).json()
    assert body["would_abstain"] is expected
    assert body["threshold"] == threshold
    final = r.final if r.final is not None else [r.b, r.a]
    assert await answer_refuses(final, body["top_score"], threshold) is expected
