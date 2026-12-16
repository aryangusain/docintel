"""Answer evaluation: the app's own answer flow per golden question, then one judge call.

Retrieval happens once per question, before this module (the caller passes each result).
``events`` is answer_events bound to the real LLM, so layers, guard and citations behave as in
the app. Waiting (throttle gap, 429 backoff) is subtracted from every recorded latency.
Missing values stay missing: every metric is {value, n, missing}, never a zero stand-in.
"""

import statistics
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, get_args

from pydantic import BaseModel

from app.core.errors import (
    LLMIncompleteError,
    LLMInvalidOutputError,
    LLMRateLimitedError,
    LLMUnavailableError,
)
from app.core.llm import StructuredLLM
from app.core.retrieval import RetrievalResult, RetrievedChunk
from app.evaluation.cache import PLACEHOLDER_NONCE, Cache, cache_key
from app.evaluation.golden import GoldenItem
from app.evaluation.judge import (
    JUDGE_MAX_OUTPUT_TOKENS,
    JudgeVerdict,
    build_judge_prompt,
    score_verdict,
)
from app.evaluation.metrics import percentile
from app.evaluation.throttle import (
    RATE_LIMIT_RETRIES,
    RATE_LIMIT_WAIT_SECONDS,
    RateLimitTap,
    Throttle,
)

ABORT_AFTER_RATE_LIMITED_ITEMS = 3
INVALID_OUTPUT_RETRIES = 1
END_TO_END_LABEL = "excludes auth, quota and network"
# Refusal outcomes of answer_events and the layer that refused.
REFUSAL_LAYERS = {
    "no_context": "layer1_no_chunks",
    "low_score": "layer1_threshold",
    "insufficient": "layer2_marker",
}
EXPECTED_LAYERS = {
    "retrieval_threshold": {"layer1_no_chunks", "layer1_threshold"},
    "generation_grounding": {"layer2_marker"},
}
TRACE_STAGES = ("fusion", "rerank", "dedup", "budget")

Kind = Literal["answered", "correct_refusal", "wrong_refusal", "missed_refusal", "error"]
JudgeStatus = Literal["live", "cache", "rate_limited", "invalid_output", "error"]


class Event(Protocol):
    """What answer_events yields (generation/answer.py AnswerEvent)."""

    event: str
    data: dict[str, Any]
    outcome: str | None


EventsFn = Callable[[str, list[RetrievedChunk], float | None], AsyncIterator[Event]]


class RateLimitAbort(Exception):
    """A daily limit, or too many rate-limited items in a row: stop, save nothing."""


class AnswerRecord(BaseModel):
    """One answer as cached and stored. Latencies exclude every wait."""

    text: str
    citations: list[int]  # valid cited source numbers, first-appearance order
    outcome: str | None  # answer_events outcome; None on error
    error: str | None  # error event code; never a refusal
    truncated: bool
    first_token_ms: float | None
    total_ms: float | None
    created_at: str
    source: Literal["live", "cache", "none"] = "live"  # none: layer 1, no LLM call


@dataclass(frozen=True)
class Question:
    item: GoldenItem
    result: RetrievalResult  # the one retrieval for this question


@dataclass(frozen=True)
class AnswerSetup:
    events: EventsFn
    judge: StructuredLLM
    tap: RateLimitTap  # the LLM inside ``events`` goes through it
    throttle: Throttle  # also the ``pace`` of the real LLM
    cache: Cache
    answer_prompt: Callable[[str, list[RetrievedChunk]], tuple[str, str]]  # placeholder nonce
    sources_text: Callable[[list[RetrievedChunk]], str]  # placeholder nonce
    key_parts: dict[str, object]  # model, thinking level, environment, pipeline version
    answer_max_output_tokens: int
    threshold: float
    llm_retries: int  # GeminiLLM's own transient retries per call
    clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class CallPlan:
    answers: int
    judges: int  # upper bound: layer-2 refusals and errors need no judge
    answer_hits: int
    judge_hits: int
    layer1: int

    def planned(self) -> int:
        return self.answers + self.judges

    def maximum(self, llm_retries: int) -> int:
        """Worst case: every call retried by GeminiLLM and by the 429 rule; judge retried once."""
        per_call = (1 + llm_retries) * (1 + RATE_LIMIT_RETRIES)
        return (self.answers + self.judges * (1 + INVALID_OUTPUT_RETRIES)) * per_call


@dataclass
class AnswerRun:
    per_query: list[dict[str, Any]]
    metrics: dict[str, Any]
    counters: Counter[str] = field(default_factory=Counter)


def classify(outcome: str | None, error: str | None, answerable: bool) -> tuple[Kind, str | None]:
    """(kind, refusing layer). An error is never a refusal."""
    if error is not None:
        return "error", None
    layer = REFUSAL_LAYERS.get(outcome or "")
    if layer is not None:
        return ("wrong_refusal" if answerable else "correct_refusal"), layer
    return ("answered" if answerable else "missed_refusal"), None


def is_layer1(result: RetrievalResult, threshold: float) -> bool:
    """The same rule answer_events applies before calling the LLM."""
    top = result.trace.top_rerank_score()
    return not result.chunks or (top is not None and top < threshold)


def needs_judge(record: AnswerRecord) -> bool:
    return record.error is None and record.outcome not in REFUSAL_LAYERS


def plan_calls(questions: list[Question], setup: AnswerSetup) -> CallPlan:
    answers = judges = answer_hits = judge_hits = layer1 = 0
    for q in questions:
        if is_layer1(q.result, setup.threshold):
            layer1 += 1
            continue
        cached = setup.cache.get(_answer_key(q, setup))
        if cached is None:
            answers += 1
            judges += 1
            continue
        answer_hits += 1
        record = AnswerRecord.model_validate(cached)
        if needs_judge(record):
            if setup.cache.get(_judge_key(q, record.text, record.citations, setup)) is None:
                judges += 1
            else:
                judge_hits += 1
    return CallPlan(answers, judges, answer_hits, judge_hits, layer1)


async def run_answers(questions: list[Question], setup: AnswerSetup) -> AnswerRun:
    """Raises RateLimitAbort (nothing to save); rerunning resumes from the cache."""
    counters: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    consecutive = 0
    for q in questions:
        record, answer_limited = await _answer(q, setup, counters)
        verdict: JudgeVerdict | None = None
        status: JudgeStatus | None = None
        judge_limited = False
        if needs_judge(record):
            verdict, status, judge_limited = await _judge(q, record, setup, counters)
        consecutive = consecutive + 1 if answer_limited or judge_limited else 0
        if consecutive >= ABORT_AFTER_RATE_LIMITED_ITEMS:
            raise RateLimitAbort(f"{consecutive} items in a row ended rate-limited")
        rows.append(_row(q, record, verdict, status))
    return AnswerRun(rows, summarize(rows), counters)


def _answer_key(q: Question, setup: AnswerSetup) -> str:
    system, prompt = setup.answer_prompt(q.item.question, q.result.chunks)
    return cache_key(
        kind="answer",
        system=system,
        prompt=prompt,
        schema=None,
        max_output_tokens=setup.answer_max_output_tokens,
        **setup.key_parts,
    )


def _judge_key(q: Question, answer: str, cited: list[int], setup: AnswerSetup) -> str:
    """The parsed citation numbers are in the prompt, so they are part of the key."""
    system, prompt = build_judge_prompt(
        q.item.question,
        setup.sources_text(q.result.chunks),
        answer,
        q.item.expected_answer,
        cited,
        PLACEHOLDER_NONCE,
    )
    return cache_key(
        kind="judge",
        system=system,
        prompt=prompt,
        schema=JudgeVerdict.model_json_schema(),
        max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS,
        **setup.key_parts,
    )


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def _answer(
    q: Question, setup: AnswerSetup, counters: Counter[str]
) -> tuple[AnswerRecord, bool]:
    """The record and whether it ended rate-limited."""
    if is_layer1(q.result, setup.threshold):  # answer_events refuses without an LLM call
        counters["layer1"] += 1
        record = await _timed(q, setup)
        return record.model_copy(
            update={"source": "none", "first_token_ms": None, "total_ms": None}
        ), False
    key = _answer_key(q, setup)
    if (cached := setup.cache.get(key)) is not None:
        counters["answers_cached"] += 1
        return AnswerRecord.model_validate(cached).model_copy(update={"source": "cache"}), False
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        setup.tap.last = None
        counters["answer_calls"] += 1
        record = await _timed(q, setup)
        if record.error != "rate_limited":
            break
        if setup.tap.last is not None and setup.tap.last.daily:
            raise RateLimitAbort("daily Gemini limit reached")
        if attempt < RATE_LIMIT_RETRIES:
            await setup.throttle.pause(RATE_LIMIT_WAIT_SECONDS)  # outside the timed section
    counters["answers_live"] += 1
    if record.error is None:
        setup.cache.put(key, record.model_dump(mode="json"))
    return record, record.error == "rate_limited"


async def _timed(q: Question, setup: AnswerSetup) -> AnswerRecord:
    start, waited = setup.clock(), setup.throttle.waited

    def elapsed_ms() -> float:
        return round((setup.clock() - start - (setup.throttle.waited - waited)) * 1000, 1)

    parts: list[str] = []
    first: float | None = None
    outcome: str | None = None
    error: str | None = None
    citations: list[int] = []
    truncated = False
    top = q.result.trace.top_rerank_score()
    async with aclosing(setup.events(q.item.question, q.result.chunks, top)) as events:
        async for ev in events:
            if ev.event == "token":
                if first is None:
                    first = elapsed_ms()
                parts.append(ev.data["text"])
            elif ev.event == "done":
                outcome = ev.outcome
                citations = [c["n"] for c in ev.data["citations"]]
                truncated = bool(ev.data["truncated"])
            else:
                error = str(ev.data["code"])
    return AnswerRecord(
        text="".join(parts),
        citations=citations,
        outcome=outcome,
        error=error,
        truncated=truncated,
        first_token_ms=first,
        total_ms=elapsed_ms(),
        created_at=_now(),
    )


async def _judge(
    q: Question, record: AnswerRecord, setup: AnswerSetup, counters: Counter[str]
) -> tuple[JudgeVerdict | None, JudgeStatus, bool]:
    """(verdict, status, ended rate-limited)."""
    key = _judge_key(q, record.text, record.citations, setup)
    if (cached := setup.cache.get(key)) is not None:
        counters["judge_cached"] += 1
        return JudgeVerdict.model_validate(cached["verdict"]), "cache", False
    system, prompt = build_judge_prompt(
        q.item.question,
        setup.sources_text(q.result.chunks),
        record.text,
        q.item.expected_answer,
        record.citations,
    )  # a fresh random nonce for the real call
    invalid = limited = 0
    while True:
        counters["judge_calls"] += 1
        try:
            verdict = await setup.judge.complete_json(
                system, prompt, JudgeVerdict, max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS
            )
        except LLMRateLimitedError as exc:
            if exc.daily:
                raise RateLimitAbort("daily Gemini limit reached") from exc
            if limited >= RATE_LIMIT_RETRIES:
                return None, "rate_limited", True
            limited += 1
            await setup.throttle.pause(RATE_LIMIT_WAIT_SECONDS)
            continue
        except LLMInvalidOutputError:
            invalid += 1
            if invalid > INVALID_OUTPUT_RETRIES:
                return None, "invalid_output", False
            continue
        except (LLMUnavailableError, LLMIncompleteError):
            return None, "error", False
        counters["judge_live"] += 1
        setup.cache.put(key, {"verdict": verdict.model_dump(mode="json"), "created_at": _now()})
        return verdict, "live", False


def _row(
    q: Question, record: AnswerRecord, verdict: JudgeVerdict | None, status: JudgeStatus | None
) -> dict[str, Any]:
    item, trace = q.item, q.result.trace
    kind, layer = classify(record.outcome, record.error, item.answerable)
    stage = item.expected_rejection_stage
    score, rejected = None, None
    if verdict is not None:
        score, rejected = score_verdict(verdict, set(record.citations))
    elif status is not None:
        rejected = status  # invalid_output, rate_limited or error
    stage_ms = {s.stage: s.ms for s in trace.stages if s.status == "ok" and s.ms is not None}
    return {
        "question_id": item.id,
        "category": item.category,
        "answerable": item.answerable,
        "kind": kind,
        "layer": layer,
        "expected_rejection_stage": stage,
        "stage_match": layer in EXPECTED_LAYERS[stage] if stage and layer else None,
        "outcome": record.outcome,
        "error": record.error,
        "truncated": record.truncated,
        "unsupported": kind in ("answered", "missed_refusal") and not record.citations,
        "answer": record.text,
        "citations": record.citations,
        "answer_source": record.source,
        "answer_created_at": record.created_at,
        "first_token_ms": record.first_token_ms,
        "generation_ms": record.total_ms,
        "trace_ms": {
            "embed": trace.embed_ms,
            "search": trace.search_ms,
            **{name: stage_ms.get(name) for name in TRACE_STAGES},
            "retrieval_total": trace.total_ms,
        },
        "needs_judge": needs_judge(record),
        "judge_source": status,
        "verdict": verdict.model_dump(mode="json") if verdict else None,
        "score": asdict(score) if score else None,
        "rejected": rejected,
    }


def _metric(values: list[float], missing: int) -> dict[str, Any]:
    return {
        "value": statistics.fmean(values) if values else None,
        "n": len(values),
        "missing": missing,
    }


def _latency(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"p50": None, "p95": None, "n": 0}
    return {"p50": percentile(values, 50), "p95": percentile(values, 95), "n": len(values)}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts come from the rows; missing values are counted, never averaged in."""
    kinds = Counter(r["kind"] for r in rows)
    judged = [r for r in rows if r["needs_judge"]]
    scores = [r["score"] for r in judged if r["score"]]
    cited = [r for r in judged if r["citations"]]
    accuracy = [r["score"]["citation_accuracy"] for r in cited if r["score"]]
    answerable_judged = [r for r in judged if r["answerable"]]
    levels = Counter(r["score"]["correctness"] for r in answerable_judged if r["score"])
    generated = [r for r in rows if r["generation_ms"] is not None and r["error"] is None]
    trace_names = ("embed", "search", *TRACE_STAGES, "retrieval_total")
    return {
        "counts": {
            "questions": len(rows),
            "answerable": sum(r["answerable"] for r in rows),
            "unanswerable": sum(not r["answerable"] for r in rows),
        },
        "refusals": {
            "kinds": {k: kinds.get(k, 0) for k in get_args(Kind)},
            "by_layer": dict(Counter(f"{r['kind']}:{r['layer']}" for r in rows if r["layer"])),
            "stage_match": sum(r["stage_match"] is True for r in rows),
            "stage_mismatch": sum(r["stage_match"] is False for r in rows),
        },
        "outcomes": {
            "error": sum(r["error"] is not None for r in rows),
            "unsupported": sum(r["unsupported"] for r in rows),
            "truncated": sum(r["truncated"] for r in rows),
        },
        "faithfulness": _metric([s["faithfulness"] for s in scores], len(judged) - len(scores)),
        "citation_accuracy": _metric(
            [a for a in accuracy if a is not None], sum(not r["score"] for r in cited)
        ),
        "correctness": {
            "levels": {lvl: levels.get(lvl, 0) for lvl in ("correct", "partial", "incorrect")},
            "n": sum(levels.values()),
            "missing": len(answerable_judged) - sum(levels.values()),
            "answerable_refused": kinds.get("wrong_refusal", 0),
        },
        "verdicts_missing": dict(Counter(r["rejected"] for r in judged if r["rejected"])),
        "latency": {
            **{
                name: _latency([v for r in rows if (v := r["trace_ms"][name]) is not None])
                for name in trace_names
            },
            "first_token": _latency(
                [r["first_token_ms"] for r in generated if r["first_token_ms"] is not None]
            ),
            "generation_total": _latency([r["generation_ms"] for r in generated]),
            "end_to_end": _latency(
                [r["trace_ms"]["retrieval_total"] + r["generation_ms"] for r in generated]
            ),
            "end_to_end_label": END_TO_END_LABEL,
        },
    }
