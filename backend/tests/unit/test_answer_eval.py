"""Answer evaluation with the real answer_events, a fake LLM, a fake judge and a fake clock."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.core.errors import LLMInvalidOutputError, LLMRateLimitedError, LLMUnavailableError
from app.core.llm import StreamEnd
from app.core.retrieval import (
    RetrievalResult,
    RetrievalTrace,
    RetrievedChunk,
    StageTrace,
    TraceItem,
)
from app.evaluation.answer_eval import (
    AnswerSetup,
    Question,
    RateLimitAbort,
    classify,
    plan_calls,
    run_answers,
)
from app.evaluation.cache import PLACEHOLDER_NONCE, Cache
from app.evaluation.golden import ExpectedSource, GoldenItem
from app.evaluation.judge import JudgeVerdict
from app.evaluation.throttle import RATE_LIMIT_WAIT_SECONDS, RateLimitTap, Throttle
from app.generation.answer import answer_events
from app.generation.prompt import ABSTAIN_MARKER, build_prompt, render_sources

THRESHOLD = -8.5
GENERATION_SECONDS = 0.5


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeLLM:
    """Each call: wait for the throttle (like GeminiLLM's pace), take GENERATION_SECONDS, then
    play the next script item (answer text or an exception). Default: a cited answer."""

    def __init__(self, clock: Clock, throttle: Throttle, *script: str | Exception) -> None:
        self.clock, self.throttle, self.script = clock, throttle, list(script)
        self.calls = 0

    async def stream(self, system: str, prompt: str) -> AsyncIterator[str | StreamEnd]:
        self.calls += 1
        await self.throttle.wait()
        self.clock.now += GENERATION_SECONDS
        step = self.script.pop(0) if self.script else "The pump runs 37 days [1]."
        if isinstance(step, Exception):
            raise step
        yield step
        yield StreamEnd(truncated=False)


class FakeJudge:
    def __init__(self, *script: JudgeVerdict | Exception) -> None:
        self.script = list(script)
        self.calls: list[tuple[str, str]] = []

    async def complete_json(self, system: str, prompt: str, schema: Any, **_: Any) -> Any:
        self.calls.append((system, prompt))
        step = self.script.pop(0) if self.script else good_verdict()
        if isinstance(step, Exception):
            raise step
        return step


def good_verdict(source: int = 1, correctness: str = "correct") -> JudgeVerdict:
    return JudgeVerdict.model_validate(
        {
            "claims": [
                {
                    "claim": "runs 37 days",
                    "supported": True,
                    "citations": [{"source": source, "supports": True}],
                }
            ],
            "correctness": correctness,
            "reason": "matches",
        }
    )


CHUNK = RetrievedChunk(
    chunk_id=uuid4(),
    document_id=uuid4(),
    filename="manual.pdf",
    page_number=2,
    section=None,
    char_start=0,
    char_end=30,
    text="The pump runs every 37 days.",
    token_count=8,
)


def question(
    n: int, *, score: float = 3.0, chunks: bool = True, answerable: bool = True, count: int = 1
):
    stage = StageTrace(
        stage="rerank",
        status="ok",
        ms=4.0,
        items=[TraceItem(chunk_id=CHUNK.chunk_id, rank=1, score=score)],
    )
    trace = RetrievalTrace(embed_ms=1.0, search_ms=2.0, total_ms=10.0, stages=[stage])
    sources = [CHUNK] + [CHUNK.model_copy(update={"chunk_id": uuid4()}) for _ in range(count - 1)]
    result = RetrievalResult(chunks=sources if chunks else [], trace=trace)
    common = {"id": f"DI-{n:03d}", "question": f"question {n}?", "expected_answer": "37 days"}
    if answerable:
        item = GoldenItem(
            **common,
            category="exact_match",
            answerable=True,
            expected_sources=[ExpectedSource(file="manual.pdf", page=2, evidence="37 days")],
        )
    else:
        item = GoldenItem(
            **common,
            category="unanswerable",
            answerable=False,
            expected_sources=[],
            unanswerable_type="off_topic",
            expected_rejection_stage="retrieval_threshold",
        )
    return Question(item, result)


def make(
    tmp_path: Path, *script: str | Exception, judge: FakeJudge | None = None, model: str = "m"
) -> tuple[AnswerSetup, FakeLLM, FakeJudge, Clock]:
    clock = Clock()
    throttle = Throttle(10, clock=clock, sleep=clock.sleep)
    llm = FakeLLM(clock, throttle, *script)
    tap = RateLimitTap(llm)
    judge = judge or FakeJudge()

    def events(q: str, chunks: list[RetrievedChunk], top: float | None) -> Any:
        return answer_events(q, chunks, tap, top_score=top, threshold=THRESHOLD)

    setup = AnswerSetup(
        events=events,
        judge=judge,
        tap=tap,
        throttle=throttle,
        cache=Cache(tmp_path / "llm"),
        answer_prompt=lambda q, c: build_prompt(q, c, PLACEHOLDER_NONCE),
        sources_text=lambda c: render_sources(c, PLACEHOLDER_NONCE),
        key_parts={"model": model, "thinking_level": "low", "environment": "local", "pv": 1},
        answer_max_output_tokens=2048,
        threshold=THRESHOLD,
        llm_retries=1,
        clock=clock,
    )
    return setup, llm, judge, clock


@pytest.mark.parametrize(
    ("outcome", "error", "answerable", "expected"),
    [
        ("ok", None, True, ("answered", None)),
        ("unsupported", None, True, ("answered", None)),
        ("truncated", None, False, ("missed_refusal", None)),
        ("no_context", None, False, ("correct_refusal", "layer1_no_chunks")),
        ("low_score", None, False, ("correct_refusal", "layer1_threshold")),
        ("insufficient", None, False, ("correct_refusal", "layer2_marker")),
        ("insufficient", None, True, ("wrong_refusal", "layer2_marker")),
        (None, "unavailable", False, ("error", None)),  # an error is never a refusal
        (None, "rate_limited", True, ("error", None)),
    ],
)
def test_classify(outcome: str | None, error: str | None, answerable: bool, expected) -> None:
    assert classify(outcome, error, answerable) == expected


async def test_layer1_refusals_make_no_call(tmp_path: Path) -> None:
    setup, llm, judge, _ = make(tmp_path)
    low = question(1, score=-20.0, answerable=False)
    empty = question(2, chunks=False, answerable=False)
    run = await run_answers([low, empty], setup)
    assert llm.calls == 0 and judge.calls == []
    assert [(r["kind"], r["layer"]) for r in run.per_query] == [
        ("correct_refusal", "layer1_threshold"),
        ("correct_refusal", "layer1_no_chunks"),
    ]
    assert [r["stage_match"] for r in run.per_query] == [True, True]
    assert run.per_query[0]["generation_ms"] is None  # no generation latency
    assert run.metrics["latency"]["generation_total"]["n"] == 0


async def test_planned_calls_match_the_calls_made(tmp_path: Path) -> None:
    setup, llm, judge, _ = make(tmp_path)
    questions = [question(1), question(2, score=-20.0, answerable=False), question(3)]
    plan = plan_calls(questions, setup)
    assert (plan.answers, plan.judges, plan.layer1) == (2, 2, 1)
    assert plan.maximum(1) == (2 + 2 * 2) * 2 * 4
    await run_answers(questions, setup)
    assert llm.calls == plan.answers and len(judge.calls) == plan.judges


async def test_a_cache_hit_makes_no_call(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path)
    first = await run_answers([question(1), question(2)], setup)
    again, llm, judge, _ = make(tmp_path)
    plan = plan_calls([question(1), question(2)], again)
    assert (plan.answers, plan.judges, plan.answer_hits, plan.judge_hits) == (0, 0, 2, 2)
    second = await run_answers([question(1), question(2)], again)
    assert llm.calls == 0 and judge.calls == []
    assert [r["answer_source"] for r in second.per_query] == ["cache", "cache"]
    # Cached entries keep their original latency.
    assert [r["generation_ms"] for r in second.per_query] == [
        r["generation_ms"] for r in first.per_query
    ]
    assert second.counters["answers_cached"] == 2 and second.counters["judge_cached"] == 2


async def test_one_model_per_run_is_in_every_key(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, model="model-a")
    await run_answers([question(1)], setup)
    other, _, _, _ = make(tmp_path, model="model-b")
    plan = plan_calls([question(1)], other)
    assert (plan.answers, plan.answer_hits) == (1, 0)


async def test_waiting_does_not_change_the_recorded_latency(tmp_path: Path) -> None:
    setup, _, _, clock = make(tmp_path)
    run = await run_answers([question(1), question(2)], setup)
    assert 6.0 - GENERATION_SECONDS in clock.sleeps  # the second call waited for its slot
    assert [r["generation_ms"] for r in run.per_query] == [500.0, 500.0]
    assert [r["first_token_ms"] for r in run.per_query] == [500.0, 500.0]
    e2e = run.metrics["latency"]["end_to_end"]
    assert e2e == {"p50": 510.0, "p95": 510.0, "n": 2}
    assert run.metrics["latency"]["end_to_end_label"] == "excludes auth, quota and network"


async def test_throttle_keeps_the_gap_between_requests() -> None:
    clock = Clock()
    throttle = Throttle(30, clock=clock, sleep=clock.sleep)  # 2 s apart
    assert [await throttle.wait() for _ in range(3)] == [0.0, 2.0, 2.0]
    clock.now += 5.0
    assert await throttle.wait() == 0.0
    assert throttle.waited == 4.0 and throttle.requests == 4


async def test_a_429_waits_outside_the_timed_section_then_retries(tmp_path: Path) -> None:
    setup, llm, _, clock = make(tmp_path, LLMRateLimitedError())
    run = await run_answers([question(1)], setup)
    assert llm.calls == 2 and RATE_LIMIT_WAIT_SECONDS in clock.sleeps
    assert run.per_query[0]["kind"] == "answered"
    assert run.per_query[0]["generation_ms"] == 500.0


async def test_a_daily_limit_aborts_at_once(tmp_path: Path) -> None:
    setup, llm, _, clock = make(tmp_path, LLMRateLimitedError(daily=True))
    with pytest.raises(RateLimitAbort, match="daily"):
        await run_answers([question(1), question(2)], setup)
    assert llm.calls == 1 and RATE_LIMIT_WAIT_SECONDS not in clock.sleeps


async def test_judge_daily_limit_aborts_at_once(tmp_path: Path) -> None:
    setup, _, judge, clock = make(tmp_path, judge=FakeJudge(LLMRateLimitedError(daily=True)))
    with pytest.raises(RateLimitAbort):
        await run_answers([question(1)], setup)
    assert len(judge.calls) == 1 and RATE_LIMIT_WAIT_SECONDS not in clock.sleeps


async def test_three_rate_limited_items_abort_and_a_rerun_resumes_from_cache(
    tmp_path: Path,
) -> None:
    limited = [LLMRateLimitedError() for _ in range(4 * 3)]
    setup, llm, _, _ = make(tmp_path, "First answer [1].", *limited)
    questions = [question(n) for n in range(1, 5)]
    with pytest.raises(RateLimitAbort, match="3 items"):
        await run_answers(questions, setup)
    assert llm.calls == 1 + 12

    rerun, llm2, _, _ = make(tmp_path)
    run = await run_answers(questions, rerun)
    assert llm2.calls == 3  # the first answer came from the cache
    assert [r["answer_source"] for r in run.per_query] == ["cache", "live", "live", "live"]


async def test_invalid_judge_output_is_retried_once_then_missing_not_zero(tmp_path: Path) -> None:
    judge = FakeJudge(LLMInvalidOutputError(), LLMInvalidOutputError())
    setup, _, judge, _ = make(tmp_path, judge=judge)
    run = await run_answers([question(1), question(2)], setup)
    assert len(judge.calls) == 3  # two for the first answer, one for the second
    assert run.per_query[0]["rejected"] == "invalid_output"
    faithfulness = run.metrics["faithfulness"]
    assert faithfulness == {"value": 1.0, "n": 1, "missing": 1}
    assert run.metrics["verdicts_missing"] == {"invalid_output": 1}
    assert run.metrics["correctness"]["missing"] == 1


async def test_all_missing_has_no_value(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, judge=FakeJudge(LLMUnavailableError()))
    run = await run_answers([question(1)], setup)
    assert run.metrics["faithfulness"] == {"value": None, "n": 0, "missing": 1}


async def test_untrusted_verdicts_are_reported_by_reason(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, judge=FakeJudge(good_verdict(source=2)))
    run = await run_answers([question(1)], setup)
    assert run.per_query[0]["score"] is None
    assert run.metrics["verdicts_missing"] == {"unknown_source": 1}


async def test_errors_unsupported_and_truncated_are_separate(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, LLMUnavailableError(), "No citation here.")
    run = await run_answers([question(1), question(2)], setup)
    assert [r["kind"] for r in run.per_query] == ["error", "answered"]
    assert run.metrics["outcomes"] == {"error": 1, "unsupported": 1, "truncated": 0}
    kinds = run.metrics["refusals"]["kinds"]
    assert kinds["error"] == 1 and kinds["correct_refusal"] == kinds["wrong_refusal"] == 0
    assert run.metrics["latency"]["generation_total"]["n"] == 1  # the error has no latency


async def test_correctness_sits_next_to_answerable_refusals(tmp_path: Path) -> None:
    judge = FakeJudge(good_verdict(correctness="partial"))
    setup, _, _, _ = make(tmp_path, ABSTAIN_MARKER, judge=judge)
    run = await run_answers([question(1), question(2)], setup)
    assert run.per_query[0]["kind"] == "wrong_refusal"
    correctness = run.metrics["correctness"]
    assert correctness["answerable_refused"] == 1
    assert correctness["levels"] == {"correct": 0, "partial": 1, "incorrect": 0}
    assert run.metrics["counts"] == {"questions": 2, "answerable": 2, "unanswerable": 0}


async def test_the_judge_sees_the_sources_as_the_answering_model_did(tmp_path: Path) -> None:
    setup, _, judge, _ = make(tmp_path)
    await run_answers([question(1)], setup)
    ((system, prompt),) = judge.calls
    assert render_sources([CHUNK], PLACEHOLDER_NONCE) in prompt
    assert "The pump runs 37 days [1]." in prompt


def judged_sources(*sources: int) -> JudgeVerdict:
    return JudgeVerdict.model_validate(
        {
            "claims": [
                {
                    "claim": "c",
                    "supported": True,
                    "citations": [{"source": s, "supports": True} for s in sources],
                }
            ],
            "correctness": "correct",
            "reason": "r",
        }
    )


async def test_a_range_citation_is_judged_as_each_number(tmp_path: Path) -> None:
    setup, _, judge, _ = make(tmp_path, "Facts [1-3].", judge=FakeJudge(judged_sources(1, 2, 3)))
    run = await run_answers([question(1, count=3)], setup)
    row = run.per_query[0]
    assert row["citations"] == [1, 2, 3]
    assert judge.calls[0][1].endswith("(exactly these): 1, 2, 3")
    assert row["rejected"] is None and row["score"]["citation_accuracy"] == 1.0


async def test_a_range_judged_as_one_number_is_not_trusted(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, "Facts [1-3].", judge=FakeJudge(judged_sources(1)))
    run = await run_answers([question(1, count=3)], setup)
    assert run.per_query[0]["rejected"] == "citation_not_judged"


async def test_parsed_citation_numbers_are_part_of_the_judge_cache_key(tmp_path: Path) -> None:
    setup, _, _, _ = make(tmp_path, "Facts [1].")
    q = question(1, count=3)
    await run_answers([q], setup)
    again, _, _, _ = make(tmp_path)
    assert plan_calls([q], again).judge_hits == 1
    # Same answer text, other parsed numbers (e.g. after a citation-parser change): a miss.
    (entry,) = [p for p in (tmp_path / "llm").iterdir() if '"outcome"' in p.read_text("utf-8")]
    record = json.loads(entry.read_text("utf-8"))
    entry.write_text(json.dumps(record | {"citations": [1, 2]}), encoding="utf-8")
    plan = plan_calls([q], again)
    assert (plan.answer_hits, plan.judge_hits, plan.judges) == (1, 0, 1)
