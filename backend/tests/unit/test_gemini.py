import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

import aiohttp
import httpx
import httpx2
import pytest
from google.genai import errors, types
from pydantic import BaseModel

import app.generation.gemini as gemini_module
from app.core.config import Settings
from app.core.errors import (
    LLMIncompleteError,
    LLMInvalidOutputError,
    LLMRateLimitedError,
    LLMUnavailableError,
)
from app.core.llm import StreamEnd
from app.generation.gemini import GeminiLLM

ECHOED_BODY = "echoed prompt text"
STOP = types.FinishReason.STOP


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "gemini_model": "flash-from-env",
        "gemini_api_key": "test-key",
        "gemini_timeout_seconds": 5,
        "gemini_deadline_seconds": 20,
        "gemini_max_retries": 2,
    }
    return Settings(_env_file=None, **{**values, **overrides})  # type: ignore[call-arg]


def chunk(
    text: str | None = None,
    finish: types.FinishReason | None = None,
    *,
    thought: bool = False,
    empty: bool = False,
) -> types.GenerateContentResponse:
    if empty:
        return types.GenerateContentResponse(candidates=[types.Candidate()])
    parts = [types.Part(text=text, thought=thought or None)] if text is not None else []
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=parts), finish_reason=finish)]
    )


def blocked() -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        prompt_feedback=types.GenerateContentResponsePromptFeedback(
            block_reason=types.BlockedReason.SAFETY
        )
    )


def server_error(code: int = 503) -> errors.APIError:
    body = {"error": {"code": code, "message": ECHOED_BODY, "status": "X"}}
    return errors.ServerError(code, body) if code >= 500 else errors.ClientError(code, body)


Step = types.GenerateContentResponse | BaseException | float  # float: seconds to stall


class FakeClient:
    """Each call to generate_content_stream plays the next script of steps."""

    def __init__(self, *scripts: list[Step]) -> None:
        self.scripts = list(scripts)
        self.calls: list[dict[str, Any]] = []
        self.closed = 0
        self.aio = self
        self.models = self

    async def generate_content_stream(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(kwargs)
        steps = self.scripts.pop(0)

        async def play() -> AsyncIterator[Any]:
            try:
                for step in steps:
                    if isinstance(step, BaseException):
                        raise step
                    if isinstance(step, float):
                        await asyncio.sleep(step)
                        continue
                    yield step
            finally:
                self.closed += 1

        return play()

    async def generate_content(self, **kwargs: Any) -> Any:
        """Non-streamed: each call plays the next script, whose first step is the result."""
        self.calls.append(kwargs)
        for step in self.scripts.pop(0):
            if isinstance(step, BaseException):
                raise step
            if isinstance(step, float):
                await asyncio.sleep(step)
                continue
            return step
        raise AssertionError("script has no response")


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def make(client: FakeClient, **overrides: Any) -> tuple[GeminiLLM, Sleeps]:
    sleeps = Sleeps()
    return GeminiLLM(settings(**overrides), client=client, sleep=sleeps), sleeps


async def collect(llm: GeminiLLM, on_item: Callable[[], Any] | None = None) -> list[Any]:
    items: list[Any] = []
    async with aclosing(llm.stream("system rules", "the prompt")) as stream:
        async for item in stream:
            items.append(item)
            if on_item is not None:
                await on_item()
    return items


# --- happy path and request -------------------------------------------------------------


async def test_streams_text_then_end_and_sends_configured_request() -> None:
    client = FakeClient([chunk("Hello "), chunk("world [1]."), chunk(None, STOP)])
    llm, sleeps = make(client)

    assert await collect(llm) == ["Hello ", "world [1].", StreamEnd(truncated=False)]
    (call,) = client.calls
    assert call["model"] == "flash-from-env"
    assert call["contents"] == "the prompt"
    config: types.GenerateContentConfig = call["config"]
    assert config.system_instruction == "system rules"
    assert config.max_output_tokens == 2048
    assert config.thinking_config is not None
    assert config.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert config.automatic_continuation is False
    assert sleeps.delays == []
    assert client.closed == 1


def test_client_is_built_with_deadline_timeout_and_no_sdk_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(gemini_module.genai, "Client", lambda **kw: captured.update(kw))
    GeminiLLM(settings(gemini_deadline_seconds=120))
    assert captured["api_key"] == "test-key"
    options: types.HttpOptions = captured["http_options"]
    assert options.timeout == 120_000  # milliseconds
    assert options.retry_options is not None and options.retry_options.attempts == 1


async def test_thought_parts_are_not_answer_text() -> None:
    client = FakeClient([chunk("thinking...", thought=True), chunk("Answer", STOP)])
    assert await collect(make(client)[0]) == ["Answer", StreamEnd(truncated=False)]


# --- finish_reason ------------------------------------------------------------------------


async def test_stop_followed_by_empty_candidate_is_complete() -> None:
    client = FakeClient([chunk("Answer", STOP), chunk(empty=True)])
    assert await collect(make(client)[0]) == ["Answer", StreamEnd(truncated=False)]


async def test_max_tokens_with_text_is_truncated() -> None:
    client = FakeClient([chunk("Partial"), chunk(None, types.FinishReason.MAX_TOKENS)])
    assert await collect(make(client)[0]) == ["Partial", StreamEnd(truncated=True)]


@pytest.mark.parametrize(
    "steps",
    [
        [chunk(None, types.FinishReason.MAX_TOKENS)],  # no text
        [chunk(None, STOP)],  # no text
        [chunk("Some", types.FinishReason.SAFETY)],
        [chunk("Some", types.FinishReason.OTHER)],
        [chunk("Some", types.FinishReason.RECITATION)],
        [chunk("Some")],  # no finish_reason at all
        [blocked()],
        [chunk("Some"), blocked()],
    ],
    ids=[
        "max-tokens-no-text",
        "stop-no-text",
        "safety",
        "other",
        "recitation",
        "missing",
        "blocked-prompt",
        "blocked-later",
    ],
)
async def test_incomplete_answers_raise_and_are_not_retried(steps: list[Step]) -> None:
    client = FakeClient(steps, [chunk("never", STOP)])
    with pytest.raises(LLMIncompleteError):
        await collect(make(client)[0])
    assert len(client.calls) == 1
    assert client.closed == 1


# --- retries --------------------------------------------------------------------------------


async def test_server_error_before_first_text_is_retried() -> None:
    client = FakeClient([server_error(503)], [chunk("thinking", thought=True), server_error(500)],
                        [chunk("Answer", STOP)])  # fmt: skip
    llm, sleeps = make(client)
    assert await collect(llm) == ["Answer", StreamEnd(truncated=False)]
    assert len(client.calls) == 3
    assert sleeps.delays == [0.5, 1.0]


async def test_error_after_first_text_is_not_retried() -> None:
    client = FakeClient([chunk("Half an "), server_error(503)], [chunk("again", STOP)])
    llm, sleeps = make(client)
    items: list[Any] = []
    with pytest.raises(LLMUnavailableError):
        async with aclosing(llm.stream("s", "p")) as stream:
            async for item in stream:
                items.append(item)
    assert items == ["Half an "]
    assert len(client.calls) == 1
    assert sleeps.delays == []


async def test_retries_are_bounded() -> None:
    client = FakeClient(*[[server_error(503)] for _ in range(5)])
    with pytest.raises(LLMUnavailableError):
        await collect(make(client, gemini_max_retries=2)[0])
    assert len(client.calls) == 3


async def test_rate_limit_is_not_retried() -> None:
    client = FakeClient([server_error(429)], [chunk("x", STOP)])
    with pytest.raises(LLMRateLimitedError):
        await collect(make(client)[0])
    assert len(client.calls) == 1


async def test_other_client_error_is_unavailable_without_retry() -> None:
    client = FakeClient([server_error(400)], [chunk("x", STOP)])
    with pytest.raises(LLMUnavailableError):
        await collect(make(client)[0])
    assert len(client.calls) == 1


async def test_unexpected_exception_propagates_unchanged_without_retry() -> None:
    client = FakeClient([ValueError("sdk bug")], [chunk("x", STOP)])
    with pytest.raises(ValueError, match="sdk bug"):
        await collect(make(client)[0])
    assert len(client.calls) == 1


# --- transport errors (aiohttp when installed, else httpx2; httpx by env override) ---------

TRANSPORT_ERRORS = [
    aiohttp.ServerDisconnectedError(),
    aiohttp.ClientOSError(104, "connection reset"),
    aiohttp.ClientPayloadError("broken body"),
    httpx2.ConnectError("refused"),
    httpx2.ReadTimeout("read timed out"),
    httpx2.RemoteProtocolError("peer closed"),
    httpx.ReadError("reset"),
    TimeoutError(),
]
TRANSPORT_IDS = [
    type(e).__module__.split(".")[0] + "." + type(e).__name__ for e in TRANSPORT_ERRORS
]


@pytest.mark.parametrize("exc", TRANSPORT_ERRORS, ids=TRANSPORT_IDS)
async def test_transport_error_before_first_text_is_retried(exc: Exception) -> None:
    client = FakeClient([exc], [chunk("Answer", STOP)])
    llm, sleeps = make(client, gemini_max_retries=1)
    assert await collect(llm) == ["Answer", StreamEnd(truncated=False)]
    assert len(client.calls) == 2
    assert len(sleeps.delays) == 1


@pytest.mark.parametrize("exc", TRANSPORT_ERRORS, ids=TRANSPORT_IDS)
async def test_transport_error_after_first_text_is_unavailable(exc: Exception) -> None:
    client = FakeClient([chunk("Half "), exc], [chunk("again", STOP)])
    with pytest.raises(LLMUnavailableError):
        await collect(make(client, gemini_max_retries=1)[0])
    assert len(client.calls) == 1


def test_missing_aiohttp_is_tolerated(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = gemini_module.importlib.import_module

    def without_aiohttp(name: str) -> Any:
        if name == "aiohttp":
            raise ImportError(name)
        return real_import(name)

    monkeypatch.setattr(gemini_module.importlib, "import_module", without_aiohttp)
    assert gemini_module._transport_errors() == (httpx2.TransportError, httpx.TransportError)


# --- timeouts ------------------------------------------------------------------------------


async def test_answer_longer_than_the_read_timeout_completes() -> None:
    steps: list[Step] = []
    for i in range(6):
        steps += [0.05, chunk(f"t{i} ")]
    client = FakeClient([*steps, chunk(None, STOP)])
    llm, _ = make(client, gemini_timeout_seconds=0.15, gemini_deadline_seconds=5)
    items = await collect(llm)  # 0.3 s in total, each read well under 0.15 s
    assert items[-1] == StreamEnd(truncated=False)
    assert len(items) == 7


async def test_stalled_first_read_times_out_and_is_retried() -> None:
    client = FakeClient([5.0], [chunk("Answer", STOP)])
    llm, sleeps = make(client, gemini_timeout_seconds=0.05)
    assert await collect(llm) == ["Answer", StreamEnd(truncated=False)]
    assert len(client.calls) == 2
    assert client.closed == 2


async def test_stalled_stream_mid_answer_is_unavailable() -> None:
    client = FakeClient([chunk("Start "), 5.0, chunk("never", STOP)])
    llm, _ = make(client, gemini_timeout_seconds=0.05)
    start = time.monotonic()
    with pytest.raises(LLMUnavailableError):
        await collect(llm)
    assert time.monotonic() - start < 1
    assert len(client.calls) == 1


async def test_deadline_caps_retries() -> None:
    client = FakeClient(*[[5.0] for _ in range(10)])
    llm = GeminiLLM(
        settings(gemini_timeout_seconds=0.05, gemini_deadline_seconds=0.3, gemini_max_retries=9),
        client=client,
        sleep=asyncio.sleep,
    )
    start = time.monotonic()
    with pytest.raises(LLMUnavailableError):
        await collect(llm)
    assert time.monotonic() - start < 1
    assert len(client.calls) < 10


async def test_slow_consumer_is_not_cancelled() -> None:
    client = FakeClient([chunk("a "), chunk("b "), chunk("c", STOP)])
    llm, _ = make(client, gemini_timeout_seconds=0.05)

    async def slow() -> None:
        await asyncio.sleep(0.1)  # longer than the per-read limit

    assert await collect(llm, slow) == ["a ", "b ", "c", StreamEnd(truncated=False)]


# --- closing and logs ----------------------------------------------------------------------


async def test_early_close_closes_the_sdk_stream() -> None:
    client = FakeClient([chunk("one "), chunk("two "), chunk("three", STOP)])
    llm, _ = make(client)
    async with aclosing(llm.stream("s", "p")) as stream:
        assert await anext(stream) == "one "
    assert client.closed == 1


async def test_logs_have_type_and_status_but_no_message(caplog: pytest.LogCaptureFixture) -> None:
    client = FakeClient([server_error(503)], [server_error(400)])
    with caplog.at_level(logging.WARNING, logger="app.generation.gemini"):
        with pytest.raises(LLMUnavailableError):
            await collect(make(client)[0])
    assert "ServerError status=503" in caplog.text
    assert "ClientError status=400" in caplog.text
    assert ECHOED_BODY not in caplog.text
    assert "the prompt" not in caplog.text


# --- pace, daily limits and complete_json ------------------------------------------------


def daily_limit() -> errors.ClientError:
    body = {
        "error": {
            "code": 429,
            "message": ECHOED_BODY,
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                    ],
                }
            ],
        }
    }
    return errors.ClientError(429, body)


class Paces:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> float:
        self.calls += 1
        return 0.0


async def test_pace_is_awaited_before_every_stream_attempt() -> None:
    pace = Paces()
    client = FakeClient([server_error(503)], [chunk("x", STOP)])
    llm = GeminiLLM(settings(), client=client, sleep=Sleeps(), pace=pace)
    await collect(llm)
    assert pace.calls == 2  # the retry is paced too


async def test_pace_wait_does_not_eat_the_deadline() -> None:
    async def slow_pace() -> float:
        return 1000.0  # reported as waited: the deadline moves by as much

    clock = iter([0.0, 900.0, 900.0, 900.0, 900.0, 900.0, 900.0])
    client = FakeClient([chunk("x", STOP)])
    llm = GeminiLLM(
        settings(), client=client, sleep=Sleeps(), pace=slow_pace, clock=lambda: next(clock)
    )
    assert (await collect(llm))[-1] == StreamEnd(truncated=False)


async def test_rate_limit_flags_a_daily_quota() -> None:
    with pytest.raises(LLMRateLimitedError) as minute:
        await collect(make(FakeClient([server_error(429)]))[0])
    assert minute.value.daily is False
    with pytest.raises(LLMRateLimitedError) as day:
        await collect(make(FakeClient([daily_limit()]))[0])
    assert day.value.daily is True


class Answer(BaseModel):
    value: int


def json_reply(
    text: str, finish: types.FinishReason | None = STOP, *, thought: str | None = None
) -> types.GenerateContentResponse:
    parts = [types.Part(text=thought, thought=True)] if thought else []
    parts.append(types.Part(text=text))
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=parts), finish_reason=finish)]
    )


async def test_complete_json_sends_the_schema_and_parses_the_reply() -> None:
    client = FakeClient([json_reply('{"value": 7}', thought="thinking...")])
    llm, _ = make(client)
    result = await llm.complete_json("sys", "prompt", Answer, max_output_tokens=8192)
    assert result == Answer(value=7)
    (call,) = client.calls
    config: types.GenerateContentConfig = call["config"]
    assert call["model"] == "flash-from-env" and call["contents"] == "prompt"
    assert config.system_instruction == "sys"
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema == Answer.model_json_schema()
    assert config.max_output_tokens == 8192
    assert config.thinking_config is not None
    assert config.thinking_config.thinking_level == types.ThinkingLevel.LOW


@pytest.mark.parametrize(
    "reply",
    [
        json_reply("not json"),
        json_reply('{"value": "x"}'),
        json_reply('{"val', types.FinishReason.MAX_TOKENS),
    ],
)
async def test_complete_json_invalid_output_raises(reply: types.GenerateContentResponse) -> None:
    client = FakeClient([reply], [json_reply('{"value": 1}')])
    with pytest.raises(LLMInvalidOutputError):
        await make(client)[0].complete_json("s", "p", Answer, max_output_tokens=10)
    assert len(client.calls) == 1  # invalid output is not retried here: the runner decides


async def test_complete_json_blocked_is_incomplete() -> None:
    client = FakeClient([blocked()])
    with pytest.raises(LLMIncompleteError):
        await make(client)[0].complete_json("s", "p", Answer, max_output_tokens=10)


async def test_complete_json_retries_transient_errors_and_paces_each_attempt() -> None:
    pace = Paces()
    sleeps = Sleeps()
    client = FakeClient([server_error(503)], [json_reply('{"value": 2}')])
    llm = GeminiLLM(settings(), client=client, sleep=sleeps, pace=pace)
    assert await llm.complete_json("s", "p", Answer, max_output_tokens=10) == Answer(value=2)
    assert pace.calls == 2 and sleeps.delays == [0.5]


async def test_complete_json_rate_limit_is_not_retried() -> None:
    client = FakeClient([daily_limit()], [json_reply('{"value": 2}')])
    with pytest.raises(LLMRateLimitedError) as exc:
        await make(client)[0].complete_json("s", "p", Answer, max_output_tokens=10)
    assert exc.value.daily and len(client.calls) == 1


async def test_complete_json_times_out_at_the_deadline() -> None:
    client = FakeClient([0.5], [0.5])
    llm, _ = make(
        client, gemini_deadline_seconds=0.2, gemini_timeout_seconds=0.1, gemini_max_retries=0
    )
    with pytest.raises(LLMUnavailableError):
        await llm.complete_json("s", "p", Answer, max_output_tokens=10)


async def test_complete_json_logs_no_output(caplog: pytest.LogCaptureFixture) -> None:
    client = FakeClient([json_reply('{"value": "secret answer text"}')])
    with caplog.at_level(logging.WARNING, logger="app.generation.gemini"):
        with pytest.raises(LLMInvalidOutputError):
            await make(client)[0].complete_json("s", "p", Answer, max_output_tokens=10)
    assert "secret answer text" not in caplog.text


async def test_complete_json_is_limited_by_the_deadline_not_the_read_timeout() -> None:
    # The reply takes longer than the per-read timeout but fits in the deadline.
    client = FakeClient([0.3, json_reply('{"value": 3}')])
    llm, _ = make(
        client, gemini_timeout_seconds=0.1, gemini_deadline_seconds=2, gemini_max_retries=0
    )
    assert await llm.complete_json("s", "p", Answer, max_output_tokens=10) == Answer(value=3)
