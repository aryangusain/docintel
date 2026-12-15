"""Gemini implementation of the LLM interface (google-genai, streamed).

Timeouts: ``gemini_timeout_seconds`` bounds each read (the request and every ``anext``), never
a ``yield``, so a slow consumer is not cancelled. ``gemini_deadline_seconds`` bounds the whole
answer, retries included; the SDK's HTTP timeout is set to it too (aiohttp applies it to the
whole streamed response).

Retries are ours alone (SDK retries and automatic stream continuation are off) and happen only
before the first answer text: after that, a retry would repeat text the user already has.

Logs carry the exception type and HTTP status only: SDK messages can echo the request body.
"""

import asyncio
import importlib
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from typing import Any

from google import genai
from google.genai import errors, types

from app.core.config import Settings
from app.core.errors import LLMIncompleteError, LLMRateLimitedError, LLMUnavailableError
from app.core.llm import StreamEnd

logger = logging.getLogger(__name__)


def _transport_errors() -> tuple[type[Exception], ...]:
    """Network error bases of the HTTP clients the SDK may use; each one is optional.

    Async calls go through aiohttp when it is installed, otherwise httpx2 (or httpx when
    GOOGLE_GENAI_HTTP_CLIENT=httpx). Their timeouts are TimeoutError or TransportError subclasses.
    """
    found: list[type[Exception]] = []
    for module_name, base in (
        ("aiohttp", "ClientError"),
        ("httpx2", "TransportError"),
        ("httpx", "TransportError"),
    ):
        try:
            found.append(getattr(importlib.import_module(module_name), base))
        except ImportError:
            continue
    return tuple(found)


_TRANSPORT = _transport_errors()
_LLM_ERRORS = (LLMRateLimitedError, LLMUnavailableError, LLMIncompleteError)
# Worth another attempt before the first text: the server or the network failed.
_TRANSIENT = (errors.ServerError, TimeoutError, *_TRANSPORT)
# Known failures that become LLMUnavailableError when not retried.
_UNAVAILABLE = (errors.APIError, TimeoutError, *_TRANSPORT)
_BACKOFF_SECONDS = 0.5


class GeminiLLM:
    def __init__(
        self,
        settings: Settings,
        client: Any = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = settings.gemini_model  # always from env (GEMINI_MODEL)
        self._read_timeout = settings.gemini_timeout_seconds
        self._deadline = settings.gemini_deadline_seconds
        self._retries = settings.gemini_max_retries
        self._config = types.GenerateContentConfig(
            max_output_tokens=settings.gemini_max_output_tokens,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel(settings.gemini_thinking_level.upper())
            ),
            automatic_continuation=False,  # it would resume a broken stream mid-answer
        )
        self._client = client or genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options=types.HttpOptions(
                timeout=round(self._deadline * 1000),  # milliseconds
                retry_options=types.HttpRetryOptions(attempts=1),  # no SDK retries
            ),
        )
        self._sleep = sleep
        self._clock = clock

    async def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        deadline = self._clock() + self._deadline
        config = self._config.model_copy(update={"system_instruction": system})
        attempt = 0
        while True:
            started = False
            try:
                sdk_stream = await self._read(
                    lambda: self._client.aio.models.generate_content_stream(
                        model=self._model, contents=prompt, config=config
                    ),
                    deadline,
                )
                async with aclosing(sdk_stream):
                    finish: types.FinishReason | None = None
                    while True:
                        try:
                            chunk = await self._read(sdk_stream.__anext__, deadline)
                        except StopAsyncIteration:
                            break
                        feedback = chunk.prompt_feedback
                        if feedback is not None and feedback.block_reason:
                            raise LLMIncompleteError()
                        candidate = chunk.candidates[0] if chunk.candidates else None
                        if candidate is None:
                            continue
                        # The last non-null value wins: a trailing empty chunk does not reset it.
                        finish = candidate.finish_reason or finish
                        for part in (candidate.content.parts if candidate.content else None) or []:
                            if part.text and not part.thought:
                                started = True
                                yield part.text
                    if started and finish == types.FinishReason.STOP:
                        yield StreamEnd(truncated=False)
                    elif started and finish == types.FinishReason.MAX_TOKENS:
                        yield StreamEnd(truncated=True)
                    else:
                        logger.warning("gemini answer incomplete: finish_reason=%s", finish)
                        raise LLMIncompleteError()
                return
            except _LLM_ERRORS:
                raise
            except Exception as exc:  # CancelledError and GeneratorExit pass through
                status = getattr(exc, "code", None)
                logger.warning(
                    "gemini attempt %d failed: %s status=%s",
                    attempt + 1,
                    type(exc).__name__,
                    status,
                )
                if isinstance(exc, errors.ClientError) and status == 429 and not started:
                    raise LLMRateLimitedError() from exc
                can_retry = (
                    not started
                    and isinstance(exc, _TRANSIENT)
                    and attempt < self._retries
                    and self._clock() + _BACKOFF_SECONDS * 2**attempt < deadline
                )
                if not can_retry:
                    if isinstance(exc, _UNAVAILABLE):
                        raise LLMUnavailableError() from exc
                    raise  # unexpected: a bug, reported as "internal" upstream
                await self._sleep(_BACKOFF_SECONDS * 2**attempt)
                attempt += 1

    async def aclose(self) -> None:
        await self._client.aio.aclose()

    async def _read[T](self, make: Callable[[], Awaitable[T]], deadline: float) -> T:
        """Await one read under min(per-read limit, time left); raise TimeoutError if none."""
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise TimeoutError
        async with asyncio.timeout(min(self._read_timeout, remaining)):
            return await make()
