"""Application settings and the single retrieval config object."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repo root
_REPO_ROOT = Path(__file__).resolve().parents[3]


class ConfigError(Exception):
    """Raised when the configuration is unusable for the current environment."""


class RetrievalConfig(BaseModel):
    """All retrieval parameters. Immutable; use ``with_overrides`` per request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Upper bounds are strict because requests may override these values.
    dense_candidates: int = Field(default=20, gt=0, le=100)
    keyword_candidates: int = Field(default=20, gt=0, le=100)
    # Reranking 15 takes ~1.4 s and other callers wait at most 3 s for their turn.
    rerank_candidates: int = Field(default=15, gt=0, le=30)
    final_context_chunks: int = Field(default=5, gt=0, le=20)
    rrf_k: int = Field(default=60, gt=0, le=1000)
    # Embedding-model tokens of the final context. Never trims at the defaults (5 x <= 510).
    context_token_budget: int = Field(default=3000, gt=0, le=8000)
    # Top reranker logit below this: refuse without calling Gemini (abstention layer 1). Logits
    # can be negative, so it is unbounded. Chosen by backend/scripts/calibrate_threshold.py on
    # eval/calibration_questions.json (not golden): off-topic 80th percentile (-8.10) rounded
    # down to 0.5, capped at lowest answerable - 1.0 (1.23). That rule replaced an earlier one
    # after the golden scores had been seen once; golden only reported: 0/34 answerable refused.
    abstain_score_threshold: float = -8.5
    # Stage switches, so Phase 4 can compare dense, +keyword, +RRF, +rerank, +dedup. Keyword
    # without RRF merges the two lists by interleaving ranks (dense 1, keyword 1, dense 2, ...).
    use_keyword: bool = True
    use_rrf: bool = True
    use_rerank: bool = True
    use_dedup: bool = True

    @model_validator(mode="after")
    def _check_stage_sizes(self) -> Self:
        if self.use_rrf and not self.use_keyword:
            raise ValueError("use_rrf requires use_keyword")
        pool = self.dense_candidates + (self.keyword_candidates if self.use_keyword else 0)
        if self.final_context_chunks > self.rerank_candidates:
            raise ValueError("final_context_chunks must be <= rerank_candidates")
        if self.rerank_candidates > pool:
            raise ValueError(
                "rerank_candidates must be <= dense_candidates (+ keyword_candidates with keyword)"
            )
        return self

    def with_overrides(self, **overrides: Any) -> Self:
        """Return a new, fully validated config with the given fields replaced.

        model_validate, not model_copy(update=...): the copy would skip bounds and the rules above.
        """
        return self.model_validate({**self.model_dump(), **overrides})


_RETRIEVAL_DEFAULTS = RetrievalConfig()


class Settings(BaseSettings):
    """Process-wide settings read from env vars and the repo-root ``.env``."""

    model_config = SettingsConfigDict(
        env_file=_REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Supabase (URL and anon key are public; the rest are backend-only secrets)
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_secret_key: SecretStr = SecretStr("")  # sb_secret_..., sent as apikey; not a JWT
    database_url: SecretStr = SecretStr("")
    supabase_storage_bucket: str = "documents"  # must match 002_storage_bucket.sql

    # Timeouts and bounded retries for Postgres and Supabase Storage (rule 6)
    db_timeout_seconds: float = Field(default=5, gt=0)
    # The chunk insert of one document can be thousands of rows: longer than one query.
    db_insert_timeout_seconds: float = Field(default=60, gt=0)
    storage_timeout_seconds: float = Field(default=10, gt=0)
    external_max_retries: int = Field(default=2, ge=0)
    # Lifetime of a signed PDF link; the open source panel fetches a new one before it ends.
    signed_url_seconds: int = Field(default=300, ge=60, le=3600)

    # Gemini. The model name always comes from env; never hardcoded.
    gemini_api_key: SecretStr = SecretStr("")
    # Default probed for latency (first token in ~1-4 s); override with GEMINI_MODEL.
    gemini_model: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    # "minimal" is deliberately not offered.
    gemini_thinking_level: Literal["low", "medium", "high"] = "low"
    gemini_timeout_seconds: float = Field(default=20, gt=0)  # per read of the stream
    gemini_deadline_seconds: float = Field(default=120, gt=0)  # whole answer, retries included
    gemini_max_retries: int = Field(default=1, ge=0)  # only before the first token
    gemini_max_output_tokens: int = Field(default=2048, gt=0)

    # Models
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    # Measured (15 candidates, 2 threads): batch 1 was fastest and peaked at 247 MB RSS; batch 64
    # peaked at 1 GB, too much for a 2 GB server.
    reranker_batch_size: int = Field(default=1, gt=0, le=64)
    reranker_threads: int | None = Field(default=None, gt=0)  # None: onnxruntime's default

    # Upload limits
    max_file_size_mb: int = Field(default=5, gt=0)
    max_pdf_pages: int = Field(default=50, gt=0)
    max_docs_per_user: int = Field(default=10, gt=0)

    # Chunking and indexing (index-time, so not part of RetrievalConfig)
    chunk_size_tokens: int = Field(default=512, gt=0)
    chunk_overlap_tokens: int = Field(default=64, ge=0)
    max_chunks_per_document: int = Field(default=1000, gt=0)
    embedding_batch_size: int = Field(default=32, gt=0)

    # Retrieval defaults; spec values live once, in RetrievalConfig
    dense_candidates: int = _RETRIEVAL_DEFAULTS.dense_candidates
    keyword_candidates: int = _RETRIEVAL_DEFAULTS.keyword_candidates
    rerank_candidates: int = _RETRIEVAL_DEFAULTS.rerank_candidates
    final_context_chunks: int = _RETRIEVAL_DEFAULTS.final_context_chunks
    rrf_k: int = _RETRIEVAL_DEFAULTS.rrf_k
    context_token_budget: int = _RETRIEVAL_DEFAULTS.context_token_budget
    abstain_score_threshold: float = _RETRIEVAL_DEFAULTS.abstain_score_threshold

    # Rate limits and quotas
    rate_limit_per_minute: int = Field(default=30, gt=0)
    daily_query_quota: int = Field(default=100, gt=0)

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if self.chunk_overlap_tokens >= self.chunk_size_tokens:
            raise ValueError("chunk_overlap_tokens must be < chunk_size_tokens")
        if self.gemini_deadline_seconds < self.gemini_timeout_seconds:
            raise ValueError("gemini_deadline_seconds must be >= gemini_timeout_seconds")
        self.retrieval_defaults()  # surface invalid retrieval env values at startup
        return self

    def retrieval_defaults(self) -> RetrievalConfig:
        """Build the env-configured default RetrievalConfig."""
        return RetrievalConfig(
            dense_candidates=self.dense_candidates,
            keyword_candidates=self.keyword_candidates,
            rerank_candidates=self.rerank_candidates,
            final_context_chunks=self.final_context_chunks,
            rrf_k=self.rrf_k,
            context_token_budget=self.context_token_budget,
            abstain_score_threshold=self.abstain_score_threshold,
        )

    def validate_for_startup(self) -> None:
        """Fail fast in production if any required secret is empty.

        Empty defaults are allowed elsewhere so tests and CI need no real keys.
        Only field names are reported, never values.
        """
        if self.environment != "production":
            return
        required: dict[str, str] = {
            "supabase_url": self.supabase_url,
            "supabase_anon_key": self.supabase_anon_key,
            "supabase_secret_key": self.supabase_secret_key.get_secret_value(),
            "database_url": self.database_url.get_secret_value(),
            "gemini_api_key": self.gemini_api_key.get_secret_value(),
        }
        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            raise ConfigError(f"Missing required settings for production: {', '.join(missing)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
