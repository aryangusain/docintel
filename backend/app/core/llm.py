"""LLM interface shared by generation/ and api/. The implementation lives in app.generation."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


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
