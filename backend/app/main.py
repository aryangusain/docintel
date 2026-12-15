"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from app.api.auth import AuthenticatedUser, get_current_user
from app.api.errors import register_error_handlers
from app.core.config import get_settings


class MeResponse(BaseModel):
    user_id: UUID


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    get_settings().validate_for_startup()  # at startup, never at import
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="DocIntel", lifespan=lifespan)
    register_error_handlers(app)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/me")
    def me(user: Annotated[AuthenticatedUser, Depends(get_current_user)]) -> MeResponse:
        return MeResponse(user_id=user.user_id)

    return app


app = create_app()
