"""Request-size guard for uploads, applied before any body byte is read.

FastAPI parses (and Starlette spools to disk) the whole multipart body before any
dependency runs, auth included. This pure ASGI middleware rejects unsized or oversized
upload requests from the headers alone, so unauthenticated clients cannot fill the disk.
The ASGI server never delivers more bytes than the declared Content-Length.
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

        raw = Headers(scope=scope).get("content-length")
        if raw is None:  # includes Transfer-Encoding: chunked
            response = JSONResponse({"detail": "Content-Length is required."}, status_code=411)
        elif not raw.isdigit():
            response = JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)
        elif int(raw) > self._max_body_bytes():
            response = JSONResponse(
                {"detail": "The file exceeds the maximum upload size."}, status_code=413
            )
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
