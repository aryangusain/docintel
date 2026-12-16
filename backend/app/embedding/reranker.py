"""FastEmbed cross-encoder (ms-marco-MiniLM-L-6-v2) implementing the Reranker interface.

ONE lock covers the load and every inference, so only one rerank runs at a time: two at once
could exhaust a 2 GB server. A caller waits at most ``turn_timeout`` seconds for its turn, then
gets RerankerBusyError and uses the previous order. The model loads lazily, inside the lock
(startup and unit tests never download it). After a failed load, calls fail at once with
RerankerLoadError for ``retry_seconds``, so a broken download does not slow every question.
"""

import logging
import math
import threading
import time
from collections.abc import Callable, Iterable
from typing import Protocol

from app.core.errors import RerankerBusyError, RerankerLoadError

logger = logging.getLogger(__name__)

TURN_TIMEOUT_SECONDS = 3.0
RETRY_SECONDS = 60.0


class _CrossEncoder(Protocol):
    def rerank(self, query: str, documents: list[str], batch_size: int) -> Iterable[float]: ...


Loader = Callable[[str, int | None], _CrossEncoder]


def _load_cross_encoder(model_name: str, threads: int | None) -> _CrossEncoder:
    from fastembed.rerank.cross_encoder import TextCrossEncoder  # heavy import: first use only

    return TextCrossEncoder(model_name, threads=threads)


class FastEmbedReranker:
    def __init__(
        self,
        model_name: str,
        batch_size: int,
        threads: int | None,
        load: Loader = _load_cross_encoder,
        *,
        turn_timeout: float = TURN_TIMEOUT_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model_name = model_name
        self._batch_size = batch_size
        self._threads = threads
        self._load = load
        self._turn_timeout = turn_timeout
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._model: _CrossEncoder | None = None
        self._failed_at: float | None = None

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        self._check_backoff()  # before waiting: a known-broken model must not cost 3 s
        if not self._lock.acquire(timeout=self._turn_timeout):
            raise RerankerBusyError()
        try:
            model = self._ensure_loaded()
            scores = [float(s) for s in model.rerank(query, texts, batch_size=self._batch_size)]
        finally:
            self._lock.release()
        if len(scores) != len(texts) or not all(math.isfinite(s) for s in scores):
            raise RuntimeError(f"unexpected reranker output: {len(scores)} scores for {len(texts)}")
        return scores

    def _check_backoff(self) -> None:
        failed_at = self._failed_at
        if failed_at is not None and self._clock() - failed_at < self._retry_seconds:
            raise RerankerLoadError()

    def _ensure_loaded(self) -> _CrossEncoder:
        """Call with the lock held."""
        if self._model is None:
            self._check_backoff()  # another caller may have failed while this one waited
            try:
                self._model = self._load(self._model_name, self._threads)
            except Exception as exc:
                self._failed_at = self._clock()
                # Once per load attempt (backoff calls do not reach here); type only, no message.
                logger.warning("reranker load failed: %s", type(exc).__name__)
                raise RerankerLoadError() from exc
            self._failed_at = None
        return self._model
