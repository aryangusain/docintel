"""Supabase Storage via its REST API (httpx), authenticated with the new secret key.

Secret keys (sb_secret_...) are not JWTs: they go in the ``apikey`` header only, never in
``Authorization: Bearer``. They act as service_role and bypass Storage policies, so this
client must only ever run on the backend.
"""

import time
from collections.abc import Callable
from typing import Any

import httpx

from app.core.config import Settings
from app.core.errors import StorageUnavailableError
from app.core.retry import call_with_retries


class _RetryableError(Exception):
    pass


def effective_status(response: httpx.Response) -> int:
    """Storage may answer HTTP 400 with the real code in the JSON body's ``statusCode``."""
    if response.status_code < 400:
        return response.status_code
    try:
        body = response.json()
    except ValueError:
        return response.status_code
    if isinstance(body, dict) and "statusCode" in body:
        try:
            return int(body["statusCode"])
        except (TypeError, ValueError):
            pass
    return response.status_code


class SupabaseStorage:
    def __init__(
        self,
        client: httpx.Client,
        bucket: str,
        retries: int,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._bucket = bucket
        self._retries = retries
        self._sleep = sleep

    def upload(self, path: str, data: bytes, content_type: str) -> None:
        # Upsert: the path is a fresh uuid, so this only makes retries idempotent.
        self._request(
            "POST",
            f"/object/{self._bucket}/{path}",
            content=data,
            headers={"Content-Type": content_type, "x-upsert": "true"},
        )

    def download(self, path: str) -> bytes:
        # A missing object (e.g. deleted during indexing) is an error here, not success.
        return self._request("GET", f"/object/{self._bucket}/{path}").content

    def delete(self, path: str) -> None:
        self._request("DELETE", f"/object/{self._bucket}/{path}", missing_ok=True)

    def signed_url(self, path: str, expires_in: int) -> str:
        # Never logged: the token in it grants read access until it expires.
        response = self._request(
            "POST", f"/object/sign/{self._bucket}/{path}", json={"expiresIn": expires_in}
        )
        try:
            signed = response.json()["signedURL"]
        except (ValueError, KeyError, TypeError) as exc:
            raise StorageUnavailableError("storage sign returned no URL") from exc
        if not isinstance(signed, str) or not signed.startswith("/"):
            raise StorageUnavailableError("storage sign returned an unexpected URL")
        return str(self._client.base_url).rstrip("/") + signed

    def close(self) -> None:
        self._client.close()

    def _request(
        self, method: str, url: str, *, missing_ok: bool = False, **kwargs: Any
    ) -> httpx.Response:
        def attempt() -> httpx.Response:
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:  # timeouts, connection errors
                raise _RetryableError(type(exc).__name__) from exc
            status = effective_status(response)
            if status < 300 or (missing_ok and status == 404):
                return response
            if status >= 500:
                raise _RetryableError(f"status {status}")
            raise StorageUnavailableError(f"storage {method} failed with status {status}")

        try:
            return call_with_retries(
                attempt, retries=self._retries, retry_on=(_RetryableError,), sleep=self._sleep
            )
        except _RetryableError as exc:
            raise StorageUnavailableError(f"storage {method} failed: {exc}") from exc


def create_storage(settings: Settings) -> SupabaseStorage:
    timeout = settings.storage_timeout_seconds
    client = httpx.Client(
        base_url=f"{settings.supabase_url.strip().rstrip('/')}/storage/v1",
        headers={"apikey": settings.supabase_secret_key.get_secret_value()},
        timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
    )
    return SupabaseStorage(client, settings.supabase_storage_bucket, settings.external_max_retries)
