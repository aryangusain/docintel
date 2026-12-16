from collections.abc import Callable

import httpx
import pytest

from app.core.config import Settings
from app.core.errors import StorageUnavailableError
from app.storage.supabase import SupabaseStorage, create_storage, effective_status

Handler = Callable[[httpx.Request], httpx.Response]


def make_storage(handler: Handler, retries: int = 2) -> tuple[SupabaseStorage, list[float]]:
    sleeps: list[float] = []
    client = httpx.Client(
        base_url="https://example.supabase.co/storage/v1",
        headers={"apikey": "sb_secret_test"},
        transport=httpx.MockTransport(handler),
    )
    return SupabaseStorage(client, "documents", retries, sleep=sleeps.append), sleeps


def test_create_storage_sends_apikey_only(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None,
        gemini_model="test-model",
        supabase_url="https://example.supabase.co/",
        supabase_secret_key="sb_secret_abc",  # noqa: S106  # fake test value
    )
    storage = create_storage(settings)
    try:
        client = storage._client
        assert client.headers["apikey"] == "sb_secret_abc"
        assert "authorization" not in client.headers
        assert str(client.base_url) == "https://example.supabase.co/storage/v1/"
        assert client.timeout.read == settings.storage_timeout_seconds
    finally:
        storage.close()


def test_upload_request_shape() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Key": "documents/u/d/f.pdf"})

    storage, _ = make_storage(handler)
    storage.upload("u/d/f.pdf", b"%PDF-data", "application/pdf")
    (request,) = seen
    assert request.method == "POST"
    assert request.url.path == "/storage/v1/object/documents/u/d/f.pdf"
    assert request.headers["apikey"] == "sb_secret_test"
    assert "authorization" not in request.headers
    assert request.headers["x-upsert"] == "true"
    assert request.headers["content-type"] == "application/pdf"
    assert request.content == b"%PDF-data"


def test_upload_retries_5xx_then_succeeds() -> None:
    responses = iter([httpx.Response(503), httpx.Response(502), httpx.Response(200)])
    storage, sleeps = make_storage(lambda _: next(responses))
    storage.upload("p", b"x", "text/plain")
    assert len(sleeps) == 2


def test_upload_retries_transport_errors_then_gives_up() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("timed out", request=request)

    storage, _ = make_storage(handler, retries=2)
    with pytest.raises(StorageUnavailableError):
        storage.upload("p", b"x", "text/plain")
    assert calls == 3  # first try + 2 retries


def test_client_error_is_not_retried() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"statusCode": "403", "error": "Unauthorized"})

    storage, _ = make_storage(handler)
    with pytest.raises(StorageUnavailableError, match="403"):
        storage.upload("p", b"x", "text/plain")
    assert calls == 1


def test_delete_treats_404_in_body_as_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        assert request.url.path == "/storage/v1/object/documents/u/d/f.pdf"
        return httpx.Response(400, json={"statusCode": "404", "error": "not_found"})

    storage, _ = make_storage(handler)
    storage.delete("u/d/f.pdf")


def test_delete_treats_plain_404_as_success() -> None:
    storage, _ = make_storage(lambda _: httpx.Response(404))
    storage.delete("p")


def test_delete_other_400_raises() -> None:
    storage, _ = make_storage(lambda _: httpx.Response(400, json={"statusCode": "400"}))
    with pytest.raises(StorageUnavailableError):
        storage.delete("p")


def test_upload_404_is_an_error() -> None:
    storage, _ = make_storage(lambda _: httpx.Response(400, json={"statusCode": "404"}))
    with pytest.raises(StorageUnavailableError):
        storage.upload("p", b"x", "text/plain")


def test_status_500_in_400_body_is_retried() -> None:
    responses = iter(
        [httpx.Response(400, json={"statusCode": "500"}), httpx.Response(200, json={})]
    )
    storage, sleeps = make_storage(lambda _: next(responses))
    storage.upload("p", b"x", "text/plain")
    assert len(sleeps) == 1


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(200), 200),
        (httpx.Response(400, json={"statusCode": "404"}), 404),
        (httpx.Response(400, json={"statusCode": 409}), 409),
        (httpx.Response(400, json={"statusCode": "nope"}), 400),
        (httpx.Response(400, json=["list"]), 400),
        (httpx.Response(502, text="<html>bad gateway</html>"), 502),
    ],
)
def test_effective_status(response: httpx.Response, expected: int) -> None:
    assert effective_status(response) == expected


def test_download_returns_bytes_from_the_object_path() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"%PDF-data")

    storage, _ = make_storage(handler)
    assert storage.download("u/d/f.pdf") == b"%PDF-data"
    assert seen[0].method == "GET"
    assert seen[0].url.path == "/storage/v1/object/documents/u/d/f.pdf"


def test_download_retries_5xx_then_succeeds() -> None:
    responses = iter([httpx.Response(503), httpx.Response(200, content=b"ok")])
    storage, sleeps = make_storage(lambda _: next(responses))
    assert storage.download("p") == b"ok"
    assert len(sleeps) == 1


def test_download_of_missing_object_is_an_error() -> None:
    storage, _ = make_storage(lambda _: httpx.Response(400, json={"statusCode": "404"}))
    with pytest.raises(StorageUnavailableError):
        storage.download("gone")


def test_signed_url_is_built_from_the_sign_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/storage/v1/object/sign/documents/user/file.pdf"
        assert request.content == b'{"expiresIn":300}'
        return httpx.Response(
            200, json={"signedURL": "/object/sign/documents/user/file.pdf?token=t"}
        )

    storage, _ = make_storage(handler)
    assert storage.signed_url("user/file.pdf", 300) == (
        "https://example.supabase.co/storage/v1/object/sign/documents/user/file.pdf?token=t"
    )


def test_signed_url_retries_5xx_then_succeeds() -> None:
    replies = iter([httpx.Response(503), httpx.Response(200, json={"signedURL": "/object/x"})])
    storage, sleeps = make_storage(lambda _: next(replies))
    assert storage.signed_url("p", 60).endswith("/storage/v1/object/x")
    assert len(sleeps) == 1


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, json={}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"signedURL": "https://evil.example/x"}),
        httpx.Response(400, json={"statusCode": "404", "error": "not_found"}),
    ],
)
def test_signed_url_without_a_usable_url_is_unavailable(reply: httpx.Response) -> None:
    storage, _ = make_storage(lambda _: reply)
    with pytest.raises(StorageUnavailableError):
        storage.signed_url("p", 60)
