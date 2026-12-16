"""Request pacing for evaluation runs, and a tap that remembers rate-limit errors.

Every wait (the rpm gap and the 429 backoff) is added to ``Throttle.waited``; timed sections
subtract it, so waiting never counts as model latency.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing

from app.core.errors import LLMRateLimitedError
from app.core.llm import LLM, StreamEnd

RATE_LIMIT_WAIT_SECONDS = 60.0
RATE_LIMIT_RETRIES = 3


class Throttle:
    """Keeps at least 60/rpm seconds between request starts."""

    def __init__(
        self,
        rpm: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if rpm <= 0:
            raise ValueError("rpm must be positive")
        self._gap = 60.0 / rpm
        self._clock = clock
        self._sleep = sleep
        self._next: float | None = None
        self.waited = 0.0
        self.requests = 0

    async def wait(self) -> float:
        """Await the next request slot (the GeminiLLM ``pace`` hook); returns the seconds waited."""
        now = self._clock()
        delay = max(0.0, self._next - now) if self._next is not None else 0.0
        if delay:
            await self._sleep(delay)
        self._next = now + delay + self._gap
        self.waited += delay
        self.requests += 1
        return delay

    async def pause(self, seconds: float) -> None:
        """A rate-limit backoff, counted as waiting."""
        await self._sleep(seconds)
        self.waited += seconds


class RateLimitTap:
    """Wraps an LLM and keeps the last LLMRateLimitedError.

    answer_events turns LLM errors into an error event, which loses the ``daily`` flag; the
    runner reads it here instead.
    """

    def __init__(self, inner: LLM) -> None:
        self._inner = inner
        self.last: LLMRateLimitedError | None = None

    async def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        try:
            async with aclosing(self._inner.stream(system, prompt)) as stream:
                async for item in stream:
                    yield item
        except LLMRateLimitedError as exc:
            self.last = exc
            raise
