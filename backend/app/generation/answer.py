"""Answer a question from retrieved chunks as a stream of events (token / done / error)."""

import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Literal

from app.core.errors import LLMIncompleteError, LLMRateLimitedError, LLMUnavailableError
from app.core.llm import LLM, StreamEnd
from app.core.retrieval import RetrievedChunk
from app.generation.citations import extract_citations
from app.generation.prompt import build_prompt

logger = logging.getLogger(__name__)

NO_CONTEXT_ANSWER = "I couldn't find anything in your documents that answers this question."
INTERNAL_ERROR_MESSAGE = "Something went wrong while answering. Please try again."

_ERROR_CODES: dict[type[Exception], str] = {
    LLMRateLimitedError: "rate_limited",
    LLMUnavailableError: "unavailable",
    LLMIncompleteError: "incomplete",
}


@dataclass(frozen=True)
class AnswerEvent:
    event: Literal["token", "done", "error"]
    data: dict[str, Any]
    invalid_citations: int = 0  # for logs only; not sent to the client


async def answer_events(
    question: str, chunks: list[RetrievedChunk], llm: LLM
) -> AsyncIterator[AnswerEvent]:
    """Tokens, then one ``done`` or one ``error``. Close it with ``contextlib.aclosing``."""
    if not chunks:  # nothing to ground an answer in: the LLM is not called
        yield AnswerEvent("token", {"text": NO_CONTEXT_ANSWER})
        yield AnswerEvent("done", {"citations": [], "no_context": True, "truncated": False})
        return

    system, prompt = build_prompt(question, chunks)
    parts: list[str] = []
    try:
        async with aclosing(llm.stream(system, prompt)) as stream:
            async for item in stream:
                if isinstance(item, StreamEnd):
                    citations, invalid = extract_citations("".join(parts), chunks)
                    data = {
                        "citations": [c.model_dump(mode="json") for c in citations],
                        "no_context": False,
                        "truncated": item.truncated,
                    }
                    yield AnswerEvent("done", data, invalid_citations=invalid)
                    return
                parts.append(item)
                yield AnswerEvent("token", {"text": item})
        raise RuntimeError("LLM stream ended without StreamEnd")
    except (LLMRateLimitedError, LLMUnavailableError, LLMIncompleteError) as exc:
        yield AnswerEvent("error", {"code": _ERROR_CODES[type(exc)], "message": str(exc)})
    except Exception as exc:  # CancelledError and GeneratorExit pass through
        logger.error("answer failed: %s", type(exc).__name__)  # type only: no message
        yield AnswerEvent("error", {"code": "internal", "message": INTERNAL_ERROR_MESSAGE})
