"""One real judge call. Opt-in only (``pytest -m gemini -k judge``): it spends API quota.

Needs GEMINI_API_KEY and GEMINI_MODEL (env or .env). No Supabase needed. Checks that Gemini
accepts the JudgeVerdict schema and returns a verdict that scores.
"""

import pytest

from app.core.config import Settings
from app.evaluation.judge import (
    JUDGE_MAX_OUTPUT_TOKENS,
    JudgeVerdict,
    build_judge_prompt,
    score_verdict,
)
from app.generation.gemini import GeminiLLM

pytestmark = pytest.mark.gemini

SOURCES = (
    'Sources:\n\n<source-0000000000000000 id="1">\nfilename: manual.pdf\npage: 2\ntext:\n'
    "The Zephyr pump is serviced every 37 days.\n</source-0000000000000000>"
)


async def test_real_judge_call_returns_a_scorable_verdict() -> None:
    settings = Settings()  # type: ignore[call-arg]
    if not settings.gemini_api_key.get_secret_value().strip():
        pytest.skip("GEMINI_API_KEY missing")
    llm = GeminiLLM(settings)
    system, prompt = build_judge_prompt(
        "How often is the Zephyr pump serviced?",
        SOURCES,
        "The Zephyr pump is serviced every 37 days [1].",
        "Every 37 days.",
        [1],
    )
    try:
        verdict = await llm.complete_json(
            system, prompt, JudgeVerdict, max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS
        )
    finally:
        await llm.aclose()
    score, rejected = score_verdict(verdict, {1})
    print(f"\nmodel={settings.gemini_model} verdict={verdict.model_dump_json()}")
    assert rejected is None and score is not None
    assert score.faithfulness == 1.0
    assert score.correctness == "correct"
