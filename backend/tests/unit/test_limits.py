import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

import app.main as main_module
from app.api.limits import MULTIPART_OVERHEAD_BYTES, BodyLimit, BodySizeLimitMiddleware
from app.core.config import Settings, get_settings
from app.ingestion.validate import MIB

LIMIT = 1000


class Recorder:
    def __init__(self) -> None:
        self.inner_called = False
        self.receive_called = False
        self.sent: list[Message] = []

    async def inner(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.inner_called = True

    async def receive(self) -> Message:
        self.receive_called = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(self, message: Message) -> None:
        self.sent.append(message)

    @property
    def status(self) -> int:
        return int(self.sent[0]["status"])


def scope(method: str = "POST", path: str = "/api/documents", **headers: str) -> Scope:
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()],
    }


async def run(s: Scope) -> Recorder:
    recorder = Recorder()
    middleware = BodySizeLimitMiddleware(
        recorder.inner, limits={"/api/documents": BodyLimit(lambda: LIMIT, "Too big.")}
    )
    await middleware(s, recorder.receive, recorder.send)
    return recorder


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        pytest.param({}, 411, id="missing"),
        pytest.param({"content_length": str(LIMIT + 1)}, 413, id="oversized"),
        pytest.param({"content_length": "abc"}, 400, id="invalid"),
        pytest.param({"content_length": "-5"}, 400, id="negative"),
        pytest.param({"content_length": "²"}, 400, id="non-ascii-digit"),
        pytest.param({"transfer_encoding": "chunked"}, 411, id="chunked"),
        pytest.param(
            {"content_length": "10", "transfer_encoding": "chunked"}, 411, id="length-and-chunked"
        ),
        pytest.param(
            {"content_length": "10", "transfer_encoding": "identity"}, 411, id="any-te-value"
        ),
    ],
)
async def test_rejected_before_body_or_app(headers: dict[str, str], status: int) -> None:
    recorder = await run(scope(**headers))
    assert recorder.status == status
    assert not recorder.inner_called
    assert not recorder.receive_called


async def test_trailing_slash_is_guarded() -> None:
    recorder = await run(scope(path="/api/documents/"))
    assert recorder.status == 411


@pytest.mark.parametrize(
    "s",
    [
        pytest.param(scope(content_length=str(LIMIT)), id="at-limit"),
        pytest.param(scope(method="GET"), id="get"),
        pytest.param(scope(path="/api/me"), id="other-path"),
        pytest.param({"type": "lifespan"}, id="lifespan"),
    ],
)
async def test_passes_through(s: Scope) -> None:
    recorder = await run(s)
    assert recorder.inner_called
    assert recorder.sent == []


# --- through the real app, without a token ------------------------------------


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    settings = Settings(_env_file=None, gemini_model="test-model", max_file_size_mb=1)  # type: ignore[call-arg]
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    app = main_module.create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    yield TestClient(app)


def test_oversized_upload_without_token_gets_413_not_401(client: TestClient) -> None:
    body = b"x" * (MIB + MULTIPART_OVERHEAD_BYTES + 1)
    resp = client.post(
        "/api/documents", content=body, headers={"Content-Type": "multipart/form-data; boundary=b"}
    )
    assert resp.status_code == 413


def test_chunked_upload_without_length_gets_411(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b"--b\r\n"

    resp = client.post(
        "/api/documents",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert resp.status_code == 411


def test_small_upload_without_token_reaches_auth(client: TestClient) -> None:
    files: Any = {"file": ("a.txt", b"hello", "text/plain")}
    assert client.post("/api/documents", files=files).status_code == 401


# --- per-route limits ----------------------------------------------------------------------


async def test_each_route_has_its_own_limit_and_message() -> None:
    limits = {
        "/api/documents": BodyLimit(lambda: 10_000, "The file exceeds the maximum upload size."),
        "/api/query": BodyLimit(lambda: 100, "Request body is too large."),
    }
    for path, length, inner, status, detail in [
        ("/api/query", "101", False, 413, "Request body is too large."),
        ("/api/query", "100", True, None, None),
        ("/api/documents", "101", True, None, None),
        ("/api/documents", "10001", False, 413, "The file exceeds the maximum upload size."),
    ]:
        recorder = Recorder()
        middleware = BodySizeLimitMiddleware(recorder.inner, limits=limits)
        await middleware(scope(path=path, content_length=length), recorder.receive, recorder.send)
        assert recorder.inner_called is inner, path
        assert not recorder.receive_called  # the body is never read by the guard
        if status is not None:
            assert recorder.status == status
            assert json.loads(recorder.sent[1]["body"]) == {"detail": detail}


def test_oversized_query_without_token_gets_413_not_401(client: TestClient) -> None:
    resp = client.post(
        "/api/query",
        content=b'{"question": "' + b"x" * (32 * 1024) + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    assert resp.json() == {"detail": "Request body is too large."}


def test_chunked_query_without_length_gets_411(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"question": "hi"}'

    resp = client.post("/api/query", content=chunks(), headers={"Content-Type": "application/json"})
    assert resp.status_code == 411


def test_small_query_without_token_reaches_auth(client: TestClient) -> None:
    assert client.post("/api/query", json={"question": "hi"}).status_code == 401
