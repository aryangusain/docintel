"""The single place where domain exceptions become HTTP responses."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.errors import AuthenticationError

logger = logging.getLogger(__name__)


async def _authentication_error(_: Request, exc: Exception) -> JSONResponse:
    logger.warning("authentication failed: %s", exc)
    return JSONResponse(
        status_code=401,
        content={"detail": "Not authenticated"},
        headers={"WWW-Authenticate": "Bearer"},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AuthenticationError, _authentication_error)
