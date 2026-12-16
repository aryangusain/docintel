"""The single place where domain exceptions become HTTP responses."""

import json
import logging
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from app.core.errors import (
    AuthenticationError,
    DocumentLimitError,
    DocumentNotFoundError,
    DuplicateDocumentError,
    EvalRunNotFoundError,
    FileTooLargeError,
    InvalidDocumentError,
    QuotaExceededError,
    RepositoryUnavailableError,
    StorageUnavailableError,
    UnsupportedFileTypeError,
)

logger = logging.getLogger(__name__)

# Their messages are written for users (see app.core.errors) and are returned as-is.
_CLIENT_ERRORS: dict[type[Exception], int] = {
    FileTooLargeError: 413,
    UnsupportedFileTypeError: 415,
    InvalidDocumentError: 422,
    DocumentLimitError: 403,
    DocumentNotFoundError: 404,
    EvalRunNotFoundError: 404,
    QuotaExceededError: 429,
}


async def _authentication_error(_: Request, exc: Exception) -> JSONResponse:
    logger.warning("authentication failed: %s", exc)
    return JSONResponse(
        status_code=401,
        content={"detail": "Not authenticated"},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _client_error(status_code: int) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
    async def handler(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(status_code=status_code, content={"detail": str(exc)})

    return handler


async def _duplicate_document(_: Request, exc: Exception) -> JSONResponse:
    existing_id = exc.existing_id if isinstance(exc, DuplicateDocumentError) else None
    return JSONResponse(
        status_code=409,
        content={"detail": str(exc), "document_id": str(existing_id)},
    )


async def _service_unavailable(_: Request, exc: Exception) -> JSONResponse:
    logger.error("dependency unavailable: %s: %s", type(exc).__name__, exc)
    return JSONResponse(
        status_code=503, content={"detail": "Service temporarily unavailable. Try again later."}
    )


async def _validation_error(_: Request, exc: Exception) -> Response:
    """422 with loc, msg and type only.

    FastAPI's default echoes ``input`` and ``ctx`` (the question, document text) and fails
    with a 500 on a lone surrogate. ensure_ascii escapes any surrogate left in ``loc``
    (a client-chosen key name) instead of failing to encode it.
    """
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    detail = [
        {"loc": list(err.get("loc", ())), "msg": str(err.get("msg", "")), "type": err.get("type")}
        for err in errors
    ]
    return Response(
        json.dumps({"detail": detail}, ensure_ascii=True),
        status_code=422,
        media_type="application/json",
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(AuthenticationError, _authentication_error)
    for exc_type, status_code in _CLIENT_ERRORS.items():
        app.add_exception_handler(exc_type, _client_error(status_code))
    app.add_exception_handler(DuplicateDocumentError, _duplicate_document)
    app.add_exception_handler(RepositoryUnavailableError, _service_unavailable)
    app.add_exception_handler(StorageUnavailableError, _service_unavailable)
