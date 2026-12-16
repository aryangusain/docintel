"""LLM interface shared by generation/ and api/. The implementation lives in app.generation."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

# Awaited before every request attempt (retries included); returns the seconds it waited.
# The evaluation throttle uses it so waiting is never counted as model time.
Pace = Callable[[], Awaitable[float]]


@dataclass(frozen=True)
class StreamEnd:
    """Always the last item of a successful stream."""

    truncated: bool  # the output-token limit cut the answer short


class LLM(Protocol):
    def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        """Answer text pieces in order, then one StreamEnd.

        Raises LLMRateLimitedError, LLMUnavailableError or LLMIncompleteError (safe messages).
        Any other exception is a bug. Close it with ``contextlib.aclosing``.
        """
        ...


class StructuredLLM(Protocol):
    async def complete_json[T: BaseModel](
        self, system: str, prompt: str, schema: type[T], *, max_output_tokens: int
    ) -> T:
        """One non-streamed reply parsed into ``schema``.

        Raises LLMRateLimitedError, LLMUnavailableError, LLMIncompleteError or
        LLMInvalidOutputError (cut off at the token limit, or not matching the schema).
        """
        ...
