import importlib
import io
import json
import logging
import time
import urllib.request
import uuid
from collections.abc import Iterator
from typing import Any
from urllib.error import URLError

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from pydantic import SecretStr

import app.main as main_module
from app.api.auth import _jwks_client, verify_token
from app.core.config import Settings, get_settings
from app.core.errors import AuthenticationError
from app.main import create_app

SUPABASE_URL = "https://example.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
USER_ID = uuid.uuid4()
KID = "test-kid"

PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
PUBLIC_JWK = {
    **ECAlgorithm.to_jwk(PRIVATE_KEY.public_key(), as_dict=True),
    "kid": KID,
    "alg": "ES256",
    "use": "sig",
}
SYMMETRIC_KEY = "symmetric-" + "0123456789abcdef" * 4  # noqa: S105


def make_settings(url: str = SUPABASE_URL) -> Settings:
    return Settings(_env_file=None, supabase_url=url, gemini_model="test-model")  # type: ignore[call-arg]


def make_token(
    key: Any = PRIVATE_KEY,
    algorithm: str = "ES256",
    kid: str | None = KID,
    drop: tuple[str, ...] = (),
    **claims: Any,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(USER_ID),
        "aud": "authenticated",
        "iss": ISSUER,
        "role": "authenticated",
        "email": "user@example.com",
        "iat": now,
        "exp": now + 3600,
    }
    payload.update(claims)
    for name in drop:
        payload.pop(name)
    headers = {"kid": kid} if kid else None
    return jwt.encode(payload, key, algorithm=algorithm, headers=headers)


class FakeOpener:
    """Stands in for urllib's opener so PyJWKClient's real cache/cooldown logic runs offline."""

    def __init__(self) -> None:
        self.calls = 0
        self.timeouts: list[float] = []
        self.error: Exception | None = None

    def open(self, _request: Any, timeout: float) -> io.BytesIO:
        self.calls += 1
        self.timeouts.append(timeout)
        if self.error:
            raise self.error
        return io.BytesIO(json.dumps({"keys": [PUBLIC_JWK]}).encode())


@pytest.fixture(autouse=True)
def jwks(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOpener]:
    opener = FakeOpener()
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_handlers: opener)
    _jwks_client.cache_clear()
    yield opener
    _jwks_client.cache_clear()


# --- verify_token -----------------------------------------------------------


def test_valid_es256_token(jwks: FakeOpener) -> None:
    user = verify_token(make_token(), make_settings())
    assert user.user_id == USER_ID
    assert user.email == "user@example.com"
    assert jwks.timeouts == [5]


def test_trailing_slash_in_url_is_tolerated() -> None:
    assert verify_token(make_token(), make_settings(url=SUPABASE_URL + "/")).user_id == USER_ID


def test_expiry_within_leeway_accepted() -> None:
    verify_token(make_token(exp=int(time.time()) - 5), make_settings())


def test_jwks_is_cached_across_requests(jwks: FakeOpener) -> None:
    for _ in range(3):
        verify_token(make_token(), make_settings())
    assert jwks.calls == 1


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(make_token(exp=int(time.time()) - 60), id="expired"),
        pytest.param(make_token(key=OTHER_PRIVATE_KEY), id="wrong-key"),
        pytest.param(make_token(aud="other"), id="wrong-aud"),
        pytest.param(make_token(iss="https://evil.supabase.co/auth/v1"), id="wrong-iss"),
        pytest.param(make_token(drop=("sub",)), id="missing-sub"),
        pytest.param(make_token(drop=("exp",)), id="missing-exp"),
        pytest.param(make_token(drop=("aud",)), id="missing-aud"),
        pytest.param(make_token(sub="not-a-uuid"), id="non-uuid-sub"),
        pytest.param(make_token(role="anon"), id="anon-role"),
        pytest.param(make_token(role="service_role"), id="service-role"),
        pytest.param(make_token(drop=("role",)), id="missing-role"),
        pytest.param(make_token(key=None, algorithm="none"), id="alg-none"),
        pytest.param(make_token(key=SYMMETRIC_KEY, algorithm="HS256"), id="hs256"),
        pytest.param(make_token(kid="unknown-kid"), id="unknown-kid"),
        pytest.param(make_token(kid=None), id="missing-kid"),
        pytest.param("garbage.not.ajwt", id="garbage"),
        pytest.param("", id="empty"),
    ],
)
def test_invalid_tokens_rejected(token: str) -> None:
    with pytest.raises(AuthenticationError):
        verify_token(token, make_settings())


def test_forged_kids_cause_bounded_refresh(jwks: FakeOpener) -> None:
    for i in range(5):
        with pytest.raises(AuthenticationError):
            verify_token(make_token(kid=f"forged-{i}"), make_settings())
    assert jwks.calls == 1  # initial fetch only; refresh is held off by the cooldown


def test_jwks_fetch_failure_fails_closed(
    jwks: FakeOpener, caplog: pytest.LogCaptureFixture
) -> None:
    jwks.error = URLError("connection refused")
    token = make_token()
    with caplog.at_level(logging.WARNING), pytest.raises(AuthenticationError):
        verify_token(token, make_settings())
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert errors
    assert "connection refused" in errors[0].getMessage()
    assert token not in caplog.text
    assert token.split(".")[2] not in caplog.text


def test_empty_url_fails_closed(jwks: FakeOpener) -> None:
    with pytest.raises(AuthenticationError):
        verify_token(make_token(iss="/auth/v1"), make_settings(url=""))
    assert jwks.calls == 0


def test_empty_email_becomes_none() -> None:
    assert verify_token(make_token(email=""), make_settings()).email is None


# --- HTTP -------------------------------------------------------------------


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = make_settings
    return TestClient(app)  # no `with`: lifespan is tested separately


def test_health_is_public(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_me_with_valid_token(client: TestClient) -> None:
    resp = client.get("/api/me", headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 200
    assert resp.json() == {"user_id": str(USER_ID)}


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="missing-header"),
        pytest.param({"Authorization": "Basic dXNlcjpwYXNz"}, id="basic-scheme"),
        pytest.param({"Authorization": "Bearer garbage"}, id="garbage"),
        pytest.param({"Authorization": f"Bearer {make_token(role='anon')}"}, id="anon"),
    ],
)
def test_me_rejects_with_401(client: TestClient, headers: dict[str, str]) -> None:
    resp = client.get("/api/me", headers=headers)
    assert resp.status_code == 401
    assert resp.headers["WWW-Authenticate"] == "Bearer"
    assert resp.json() == {"detail": "Not authenticated"}


def test_jwks_outage_returns_401(client: TestClient, jwks: FakeOpener) -> None:
    jwks.error = URLError("connection refused")
    resp = client.get("/api/me", headers={"Authorization": f"Bearer {make_token()}"})
    assert resp.status_code == 401


def test_failure_logged_without_token(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    token = make_token(aud="other")
    with caplog.at_level(logging.WARNING, logger="app.api.errors"):
        client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert "authentication failed" in caplog.text
    assert token not in caplog.text
    assert token.split(".")[2] not in caplog.text


# --- lifespan ---------------------------------------------------------------


def test_lifespan_runs_startup_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class StubSettings:
        # No DB or storage configured: lifespan must not open any connection.
        database_url = SecretStr("")
        supabase_url = ""
        supabase_secret_key = SecretStr("")
        gemini_api_key = SecretStr("")  # no LLM client either
        embedding_model = "bge"  # loaded lazily: never here
        embedding_batch_size = 1
        reranker_model = "minilm"  # loaded lazily too
        reranker_batch_size = 1
        reranker_threads = None
        environment = "test"  # no warm-up thread outside production
        log_level = "INFO"

        def validate_for_startup(self) -> None:
            calls.append("validated")

    monkeypatch.setattr(main_module, "get_settings", StubSettings)
    with TestClient(create_app()):
        assert calls == ["validated"]


def test_import_does_not_load_settings() -> None:
    get_settings.cache_clear()
    importlib.reload(main_module)
    info = get_settings.cache_info()
    assert info.hits + info.misses == 0
