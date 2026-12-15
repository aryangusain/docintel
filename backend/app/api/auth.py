"""Verification of Supabase access tokens against the project's JWKS (ES256/RS256)."""

import logging
from functools import lru_cache
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError
from pydantic import BaseModel, ConfigDict

from app.core.config import Settings, get_settings
from app.core.errors import AuthenticationError

logger = logging.getLogger(__name__)

_AUDIENCE = "authenticated"
_ROLE = "authenticated"
_LEEWAY_SECONDS = 10
# Asymmetric only: HS256 is refused, which also blocks algorithm-confusion attacks.
_ALGORITHMS = ["ES256", "RS256"]
_JWKS_TIMEOUT_SECONDS = 5
_JWKS_LIFESPAN_SECONDS = 300
# After any fetch, unknown kids cannot force another refresh for this long.
_JWKS_REFRESH_COOLDOWN_SECONDS = 30

# auto_error=False so missing credentials reach our handler as 401, not FastAPI's 403.
_bearer = HTTPBearer(auto_error=False)


class AuthenticatedUser(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    email: str | None


@lru_cache(maxsize=8)
def _jwks_client(jwks_url: str) -> PyJWKClient:
    # No cache_keys: that LRU never expires, so revoked keys would stay trusted.
    return PyJWKClient(
        jwks_url,
        cache_jwk_set=True,
        lifespan=_JWKS_LIFESPAN_SECONDS,
        timeout=_JWKS_TIMEOUT_SECONDS,
        cooldown_duration=_JWKS_REFRESH_COOLDOWN_SECONDS,
    )


def verify_token(token: str, settings: Settings) -> AuthenticatedUser:
    """Verify a Supabase access token. Raises AuthenticationError on any failure."""
    base_url = settings.supabase_url.strip().rstrip("/")
    if not base_url:
        raise AuthenticationError("Supabase URL not configured")

    try:
        client = _jwks_client(f"{base_url}/auth/v1/.well-known/jwks.json")
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=_ALGORITHMS,  # pinned; never taken from the token header
            audience=_AUDIENCE,
            issuer=f"{base_url}/auth/v1",
            leeway=_LEEWAY_SECONDS,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except PyJWKClientConnectionError as exc:
        logger.error("JWKS fetch failed: %s", exc)
        raise AuthenticationError("JWKS unavailable") from exc
    except (PyJWKClientError, jwt.InvalidTokenError) as exc:
        raise AuthenticationError(f"{type(exc).__name__}: {exc}") from exc

    # Rejects anon and service_role keys.
    if claims.get("role") != _ROLE:
        raise AuthenticationError("token role is not 'authenticated'")

    try:
        user_id = UUID(str(claims["sub"]))
    except ValueError as exc:
        raise AuthenticationError("sub is not a UUID") from exc

    email = claims.get("email")
    return AuthenticatedUser(
        user_id=user_id, email=email if isinstance(email, str) and email else None
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthenticatedUser:
    if credentials is None:
        raise AuthenticationError("missing or non-Bearer Authorization header")
    return verify_token(credentials.credentials, settings)
