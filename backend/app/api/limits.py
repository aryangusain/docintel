"""Request-size guard for uploads, applied before any body byte is read.

FastAPI parses (and Starlette spools to disk) the whole multipart body before any
dependency runs, auth included. This pure ASGI middleware rejects unsized or oversized
upload requests from the headers alone, so unauthenticated clients cannot fill the disk.

Any Transfer-Encoding header is refused first: when it is present, uvicorn's h11 parser
frames the body by it and ignores Content-Length, so the declared length would bound
nothing. Without Transfer-Encoding, the server frames the body by Content-Length.
Nginx client_max_body_size is added as an outer layer in Phase 5.
"""

from collections.abc import Callable

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Room for multipart boundaries and part headers around the file itself.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


class UploadSizeLimitMiddleware:
    def __init__(self, app: ASGIApp, *, path: str, max_body_bytes: Callable[[], int]) -> None:
        self.app = app
        self._path = path.rstrip("/")
        self._max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or scope["path"].rstrip("/") != self._path
        ):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        raw = headers.get("content-length")
        if "transfer-encoding" in headers or raw is None:
            response = JSONResponse(
                {"detail": "Content-Length is required; Transfer-Encoding is not allowed."},
                status_code=411,
            )
        elif not (raw.isascii() and raw.isdigit()):  # "²".isdigit() is True; int() rejects it
            response = JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
        elif int(raw) > self._max_body_bytes():
            response = JSONResponse(
                {"detail": "The file exceeds the maximum upload size."}, status_code=413
            )
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
