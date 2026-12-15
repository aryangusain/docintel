"""Bounded retries with exponential backoff for external calls (rule 6)."""

import logging
import time
from collections.abc import Callable

logger = logging.getLogger(__name__)


def call_with_retries[T](
    fn: Callable[[], T],
    *,
    retries: int,
    retry_on: tuple[type[Exception], ...],
    base_delay_seconds: float = 0.2,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``fn``; on ``retry_on`` errors retry at most ``retries`` times, then re-raise."""
    attempt = 0
    while True:
        try:
            return fn()
        except retry_on as exc:
            if attempt >= retries:
                raise
            # Type name only: exception text may carry hostnames or query details.
            logger.warning("transient %s, retry %d/%d", type(exc).__name__, attempt + 1, retries)
            sleep(base_delay_seconds * 2**attempt)
            attempt += 1
