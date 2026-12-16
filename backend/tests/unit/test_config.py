import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import ConfigError, RetrievalConfig, Settings

SECRET_ENV = {
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_ANON_KEY": "anon-value",
    "SUPABASE_SECRET_KEY": "sb_secret_test-value",
    "DATABASE_URL": "postgresql://u:p@localhost:5432/db",
    "GEMINI_API_KEY": "gemini-value",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Remove any Settings-related env vars from the developer's shell."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    return monkeypatch


def make_settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


# --- RetrievalConfig -------------------------------------------------------


def test_retrieval_defaults_match_spec() -> None:
    cfg = RetrievalConfig()
    assert cfg.dense_candidates == 20
    assert cfg.keyword_candidates == 20
    assert cfg.rerank_candidates == 15
    assert cfg.final_context_chunks == 5
    assert cfg.rrf_k == 60
    assert cfg.abstain_score_threshold == -8.5  # measured, see core/config.py


def test_retrieval_config_is_frozen() -> None:
    cfg = RetrievalConfig()
    with pytest.raises(ValidationError):
        cfg.rrf_k = 10  # type: ignore[misc]


def test_retrieval_config_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        RetrievalConfig(unknown=1)  # type: ignore[call-arg]


def test_with_overrides_returns_new_validated_copy() -> None:
    base = RetrievalConfig()
    updated = base.with_overrides(rrf_k=10, final_context_chunks=3)
    assert updated.rrf_k == 10
    assert updated.final_context_chunks == 3
    assert base.rrf_k == 60
    assert base.final_context_chunks == 5


@pytest.mark.parametrize(
    "overrides",
    [
        {"dense_candidates": 0},
        {"rrf_k": -1},
        {"final_context_chunks": 16},
        {"dense_candidates": 5, "keyword_candidates": 5, "rerank_candidates": 11},
        {"not_a_field": 1},
    ],
)
def test_with_overrides_rejects_invalid(overrides: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        RetrievalConfig().with_overrides(**overrides)


def test_stage_switches_default_on() -> None:
    cfg = RetrievalConfig()
    assert (cfg.use_keyword, cfg.use_rrf, cfg.use_rerank, cfg.use_dedup) == (True,) * 4
    assert cfg.context_token_budget == 3000


@pytest.mark.parametrize(
    ("field", "highest"),
    [
        ("dense_candidates", 100),
        ("keyword_candidates", 100),
        ("rerank_candidates", 30),
        ("final_context_chunks", 20),
        ("rrf_k", 1000),
        ("context_token_budget", 8000),
    ],
)
def test_strict_upper_bounds(field: str, highest: int) -> None:
    big = {"dense_candidates": 100, "keyword_candidates": 100, "rerank_candidates": 30}
    assert getattr(RetrievalConfig().with_overrides(**{**big, field: highest}), field) == highest
    with pytest.raises(ValidationError):
        RetrievalConfig().with_overrides(**{**big, field: highest + 1})


def test_rrf_without_keyword_is_rejected() -> None:
    with pytest.raises(ValidationError, match="use_rrf requires use_keyword"):
        RetrievalConfig(use_keyword=False)
    dense_only = RetrievalConfig(use_keyword=False, use_rrf=False)
    assert dense_only.use_keyword is False


def test_without_keyword_the_pool_is_dense_only() -> None:
    # 15 rerank candidates fit 20 dense, but not 10 dense once keyword is off.
    RetrievalConfig(dense_candidates=10, keyword_candidates=10)
    with pytest.raises(ValidationError, match="rerank_candidates"):
        RetrievalConfig(dense_candidates=10, use_keyword=False, use_rrf=False)


@pytest.mark.parametrize(
    "overrides",
    [
        {"rerank_candidates": 0},  # bound
        {"use_rrf": True, "use_keyword": False},  # combination rule
        {"final_context_chunks": 6, "rerank_candidates": 5},  # size rule
        {"user_id": "x"},  # unknown field
    ],
)
def test_with_overrides_really_revalidates(overrides: dict[str, object]) -> None:
    # model_copy(update=...) would accept all of these silently.
    assert RetrievalConfig().model_copy(update=overrides) is not None
    with pytest.raises(ValidationError):
        RetrievalConfig().with_overrides(**overrides)


def test_abstain_threshold_allows_negative_logits() -> None:
    assert RetrievalConfig(abstain_score_threshold=-3.5).abstain_score_threshold == -3.5


# --- Settings --------------------------------------------------------------


def test_settings_reads_env(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("GEMINI_MODEL", "some-flash-model")
    clean_env.setenv("GEMINI_THINKING_LEVEL", "high")
    clean_env.setenv("MAX_FILE_SIZE_MB", "7")
    s = make_settings()
    assert s.gemini_model == "some-flash-model"
    assert s.gemini_thinking_level == "high"
    assert s.max_file_size_mb == 7
    assert s.environment == "local"


def test_settings_defaults() -> None:
    s = make_settings()
    assert s.gemini_thinking_level == "low"
    assert s.chunk_size_tokens == 512
    assert s.chunk_overlap_tokens == 64
    assert s.max_pdf_pages == 50
    assert s.max_docs_per_user == 10
    assert s.retrieval_defaults() == RetrievalConfig()


def test_gemini_defaults(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.delenv("GEMINI_MODEL")
    s = make_settings()
    assert s.gemini_model == "gemini-3.5-flash-lite"
    assert (s.gemini_timeout_seconds, s.gemini_max_retries) == (20, 1)
    assert s.gemini_deadline_seconds == 120
    assert s.gemini_max_output_tokens == 2048


def test_empty_gemini_model_raises(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("GEMINI_MODEL", "")
    with pytest.raises(ValidationError):
        make_settings()


def test_env_flows_into_retrieval_defaults(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("DENSE_CANDIDATES", "30")
    clean_env.setenv("ABSTAIN_SCORE_THRESHOLD", "-2.0")
    cfg = make_settings().retrieval_defaults()
    assert cfg.dense_candidates == 30
    assert cfg.abstain_score_threshold == -2.0


@pytest.mark.parametrize(
    ("name", "value"),
    [("FINAL_CONTEXT_CHUNKS", "50"), ("RERANK_CANDIDATES", "40"), ("CONTEXT_TOKEN_BUDGET", "9000")],
)
def test_invalid_retrieval_env_fails_at_construction(
    clean_env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    # Settings is built first thing in lifespan, so this stops startup, naming the field.
    clean_env.setenv(name, value)
    with pytest.raises(ValidationError, match=name.lower()):
        make_settings()


@pytest.mark.parametrize("level", ["minimal", "extreme"])
def test_unsupported_thinking_level_rejected(clean_env: pytest.MonkeyPatch, level: str) -> None:
    clean_env.setenv("GEMINI_THINKING_LEVEL", level)
    with pytest.raises(ValidationError):
        make_settings()


def test_gemini_deadline_shorter_than_read_timeout_rejected(
    clean_env: pytest.MonkeyPatch,
) -> None:
    clean_env.setenv("GEMINI_TIMEOUT_SECONDS", "30")
    clean_env.setenv("GEMINI_DEADLINE_SECONDS", "10")
    with pytest.raises(ValidationError):
        make_settings()


def test_overlap_must_be_smaller_than_chunk(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("CHUNK_SIZE_TOKENS", "64")
    clean_env.setenv("CHUNK_OVERLAP_TOKENS", "64")
    with pytest.raises(ValidationError):
        make_settings()


SECRET_FIELDS = ("database_url", "supabase_secret_key", "gemini_api_key")


def test_secret_fields_are_secretstr() -> None:
    # A plain str here would print in repr(); pytest shows repr(Settings) on failures.
    for name in SECRET_FIELDS:
        assert Settings.model_fields[name].annotation is SecretStr, name


def test_secrets_not_in_repr(clean_env: pytest.MonkeyPatch) -> None:
    values = {
        "DATABASE_URL": "postgresql://user:db-pass-5f2a@db.example:5432/postgres",
        "SUPABASE_SECRET_KEY": "sb_secret_key-7c1e",
        "GEMINI_API_KEY": "gemini-key-3d8f",
    }
    for key, value in values.items():
        clean_env.setenv(key, value)
    s = make_settings()
    text = repr(s) + str(s) + repr(s.model_dump()) + f"{s}"
    for value in values.values():
        assert value not in text
    assert "db-pass-5f2a" not in text  # not even the password part of the URL
    assert text.count("**********") >= len(values) * 2
    assert s.database_url.get_secret_value() == values["DATABASE_URL"]  # still usable


def test_settings_is_frozen() -> None:
    s = make_settings()
    with pytest.raises(ValidationError):
        s.gemini_model = "other"  # type: ignore[misc]


# --- Startup check ---------------------------------------------------------


def test_startup_check_raises_in_production_with_empty_secrets(
    clean_env: pytest.MonkeyPatch,
) -> None:
    clean_env.setenv("ENVIRONMENT", "production")
    clean_env.setenv("SUPABASE_URL", SECRET_ENV["SUPABASE_URL"])
    with pytest.raises(ConfigError) as exc:
        make_settings().validate_for_startup()
    message = str(exc.value)
    assert "gemini_api_key" in message
    assert "database_url" in message
    assert "supabase_url" not in message


def test_startup_check_passes_in_production_with_all_secrets(
    clean_env: pytest.MonkeyPatch,
) -> None:
    clean_env.setenv("ENVIRONMENT", "production")
    for key, value in SECRET_ENV.items():
        clean_env.setenv(key, value)
    make_settings().validate_for_startup()


def test_startup_check_skipped_outside_production() -> None:
    make_settings().validate_for_startup()


def test_there_is_no_jwt_secret_setting() -> None:
    # Tokens are verified against the JWKS (ES256/RS256); a shared secret is never used.
    assert not any("jwt" in name for name in Settings.model_fields)
