"""One small real Gemini call. Opt-in only (``pytest -m gemini``): it spends API quota.

Needs GEMINI_API_KEY and GEMINI_MODEL (env or .env). No Supabase needed.
"""

from contextlib import aclosing

import pytest

from app.core.config import Settings
from app.core.llm import StreamEnd
from app.generation.gemini import GeminiLLM

pytestmark = pytest.mark.gemini


async def test_real_stream_answers_and_ends() -> None:
    settings = Settings()  # type: ignore[call-arg]
    if not settings.gemini_api_key.get_secret_value().strip():
        pytest.skip("GEMINI_API_KEY missing")
    llm = GeminiLLM(settings)
    system = "Answer only from the source. Cite it as [1]. Be brief."
    prompt = "Source [1]: The Zephyr pump is serviced every 37 days.\n\nQuestion: How often?"

    items = []
    async with aclosing(llm.stream(system, prompt)) as stream:
        async for item in stream:
            items.append(item)

    *texts, end = items
    answer = "".join(texts)
    print(f"\nmodel={settings.gemini_model} end={end} answer={answer!r}")
    assert isinstance(end, StreamEnd)
    assert all(isinstance(t, str) for t in texts)
    assert "37" in answer
