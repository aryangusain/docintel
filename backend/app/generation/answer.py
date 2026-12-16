"""Answer a question from retrieved chunks as a stream of events (token / done / error)."""

import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Literal

from app.core.errors import LLMIncompleteError, LLMRateLimitedError, LLMUnavailableError
from app.core.llm import LLM, StreamEnd
from app.core.retrieval import RetrievedChunk
from app.generation.citations import Citation, extract_citations
from app.generation.guard import OutputGuard
from app.generation.prompt import ABSTAIN_MARKER, build_prompt, new_nonce

logger = logging.getLogger(__name__)

NO_CONTEXT_ANSWER = "I couldn't find anything in your documents that answers this question."
INSUFFICIENT_ANSWER = "Your documents don't contain the answer to this question."
INTERNAL_ERROR_MESSAGE = "Something went wrong while answering. Please try again."
# Raise whenever the prompt, the output guard or the citation logic changes: it is part of the
# evaluation cache keys, so cached answers and verdicts from older logic are not reused.
PIPELINE_VERSION = 1

_ERROR_CODES: dict[type[Exception], str] = {
    LLMRateLimitedError: "rate_limited",
    LLMUnavailableError: "unavailable",
    LLMIncompleteError: "incomplete",
}

Outcome = Literal["ok", "no_context", "low_score", "insufficient", "unsupported", "truncated"]


@dataclass(frozen=True)
class AnswerEvent:
    event: Literal["token", "done", "error"]
    data: dict[str, Any]
    # For logs only; never sent to the client.
    outcome: Outcome | None = None  # set on done
    invalid_citations: int = 0
    redactions: int = 0


async def answer_events(
    question: str,
    chunks: list[RetrievedChunk],
    llm: LLM,
    *,
    top_score: float | None,
    threshold: float,
) -> AsyncIterator[AnswerEvent]:
    """Tokens, then one ``done`` or one ``error``. Close it with ``contextlib.aclosing``.

    done: ``{"citations", "abstain": null | "no_match" | "insufficient", "unsupported",
    "truncated"}``. Abstentions send one fixed token first; the LLM's text never reaches the
    client then. ``unsupported``: the answer finished with no valid citation.
    """
    # Layer 1: nothing relevant was retrieved, so the LLM is not called. top_score is None when
    # reranking was skipped or failed: there is no logit, so only "no chunks" counts then.
    if not chunks or (top_score is not None and top_score < threshold):
        yield AnswerEvent("token", {"text": NO_CONTEXT_ANSWER})
        yield _done([], "no_match", "no_context" if not chunks else "low_score")
        return

    nonce = new_nonce()
    system, prompt = build_prompt(question, chunks, nonce)
    guard = OutputGuard(ABSTAIN_MARKER, (nonce,))  # the nonce never reaches the client
    sent: list[str] = []
    try:
        async with aclosing(llm.stream(system, prompt)) as stream:
            async for item in stream:
                if isinstance(item, StreamEnd):
                    if rest := guard.finish():
                        sent.append(rest)
                        yield AnswerEvent("token", {"text": rest})
                    citations, invalid = extract_citations("".join(sent), chunks)
                    outcome: Outcome = "ok"
                    if not citations:
                        outcome = "unsupported"
                    if item.truncated:
                        outcome = "truncated"
                    yield _done(
                        citations,
                        None,
                        outcome,
                        truncated=item.truncated,
                        invalid=invalid,
                        redactions=guard.redactions,
                    )
                    return
                text = guard.feed(item)
                if guard.abstained:
                    break  # leaving the block closes the LLM stream: nothing more is read
                if text:
                    sent.append(text)
                    yield AnswerEvent("token", {"text": text})
        if guard.abstained:  # layer 2: the model said the sources do not answer it
            yield AnswerEvent("token", {"text": INSUFFICIENT_ANSWER})
            yield _done([], "insufficient", "insufficient")
            return
        raise RuntimeError("LLM stream ended without StreamEnd")
    except (LLMRateLimitedError, LLMUnavailableError, LLMIncompleteError) as exc:
        yield AnswerEvent("error", {"code": _ERROR_CODES[type(exc)], "message": str(exc)})
    except Exception as exc:  # CancelledError and GeneratorExit pass through
        logger.error("answer failed: %s", type(exc).__name__)  # type only: no message
        yield AnswerEvent("error", {"code": "internal", "message": INTERNAL_ERROR_MESSAGE})


def _done(
    citations: list[Citation],
    abstain: Literal["no_match", "insufficient"] | None,
    outcome: Outcome,
    *,
    truncated: bool = False,
    invalid: int = 0,
    redactions: int = 0,
) -> AnswerEvent:
    data = {
        "citations": [c.model_dump(mode="json") for c in citations],
        "abstain": abstain,
        "unsupported": abstain is None and not citations,
        "truncated": truncated,
    }
    return AnswerEvent(
        "done", data, outcome=outcome, invalid_citations=invalid, redactions=redactions
    )
