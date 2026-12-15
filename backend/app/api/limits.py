"""Per-route request-size guard, applied before any body byte is read.

FastAPI reads the whole body (multipart spooled to disk, JSON into memory) before any
dependency runs, auth included. This pure ASGI middleware rejects unsized or oversized
POSTs to the guarded routes from the headers alone, so unauthenticated clients cannot fill
disk or memory.

Any Transfer-Encoding header is refused first: when it is present, uvicorn's h11 parser
frames the body by it and ignores Content-Length, so the declared length would bound
nothing. Without Transfer-Encoding, the server frames the body by Content-Length.
Nginx client_max_body_size is added as an outer layer in Phase 5.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

# Room for multipart boundaries and part headers around the file itself.
MULTIPART_OVERHEAD_BYTES = 64 * 1024


@dataclass(frozen=True)
class BodyLimit:
    max_bytes: Callable[[], int]  # read per request, so settings are not needed at import
    message: str  # the 413 detail


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, *, limits: Mapping[str, BodyLimit]) -> None:
        self.app = app
        self._limits = {path.rstrip("/"): limit for path, limit in limits.items()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = (
            self._limits.get(scope["path"].rstrip("/"))
            if scope["type"] == "http" and scope["method"] == "POST"
            else None
        )
        if limit is None:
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
        elif int(raw) > limit.max_bytes():
            response = JSONResponse({"detail": limit.message}, status_code=413)
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
