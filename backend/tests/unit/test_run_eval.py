from app.core.config import Settings
from scripts.run_eval import _answer_snapshot


def test_answer_run_config_records_the_judge_model() -> None:
    settings = Settings(_env_file=None, gemini_model="model-from-env")  # type: ignore[call-arg]
    snapshot = _answer_snapshot(settings, rpm=10)
    assert snapshot["judge_model"] == "model-from-env"
    assert snapshot["gemini_model"] == "model-from-env"
