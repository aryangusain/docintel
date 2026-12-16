import logging
import threading
import time
import uuid
from collections.abc import Iterable

import pytest

from app.core.errors import RerankerBusyError, RerankerLoadError
from app.core.retrieval import RetrievedChunk
from app.embedding.reranker import FastEmbedReranker
from app.retrieval.rerank import rerank


class FakeModel:
    """Records batch sizes and how many inferences overlap."""

    def __init__(self, hold: float = 0.0) -> None:
        self.hold = hold
        self.batch_sizes: list[int] = []
        self.active = 0
        self.max_active = 0
        self.started = threading.Event()
        self.release: threading.Event | None = None
        self.fail_next = False
        self.output: list[float] | None = None
        self._count_lock = threading.Lock()

    def rerank(self, query: str, documents: list[str], batch_size: int) -> Iterable[float]:
        with self._count_lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.batch_sizes.append(batch_size)
            self.started.set()
            if self.release is not None:
                self.release.wait(5)
            time.sleep(self.hold)
            if self.fail_next:
                self.fail_next = False
                raise ValueError("inference broke")
            return self.output if self.output is not None else [float(len(d)) for d in documents]
        finally:
            with self._count_lock:
                self.active -= 1


class Loader:
    def __init__(self, model: FakeModel) -> None:
        self.model = model
        self.calls: list[tuple[str, int | None]] = []
        self.fail = False

    def __call__(self, name: str, threads: int | None) -> FakeModel:
        self.calls.append((name, threads))
        if self.fail:
            raise OSError("download failed")
        return self.model


def make(
    model: FakeModel | None = None, *, batch_size: int = 1, turn_timeout: float = 3.0, **kw: object
) -> tuple[FastEmbedReranker, Loader]:
    loader = Loader(model or FakeModel())
    reranker = FastEmbedReranker(
        "m",
        batch_size,
        2,
        loader,
        turn_timeout=turn_timeout,
        **kw,  # type: ignore[arg-type]
    )
    return reranker, loader


def test_batch_size_and_threads_reach_fastembed() -> None:
    reranker, loader = make(batch_size=4)
    assert reranker.score("q", ["a", "bb"]) == [1.0, 2.0]
    assert loader.model.batch_sizes == [4]
    assert loader.calls == [("m", 2)]


def test_empty_input_does_not_load() -> None:
    reranker, loader = make()
    assert reranker.score("q", []) == []
    assert loader.calls == []


def test_concurrent_calls_never_run_inference_together_and_load_once() -> None:
    model = FakeModel(hold=0.02)
    reranker, loader = make(model)
    threads = [threading.Thread(target=reranker.score, args=("q", ["a"])) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert model.max_active == 1
    assert len(model.batch_sizes) == 6
    assert len(loader.calls) == 1


def test_a_call_that_waits_too_long_is_busy() -> None:
    model = FakeModel()
    model.release = threading.Event()
    reranker, _ = make(model, turn_timeout=0.05)
    holder = threading.Thread(target=reranker.score, args=("q", ["a"]))
    holder.start()
    assert model.started.wait(5)
    started = time.perf_counter()
    with pytest.raises(RerankerBusyError):
        reranker.score("q", ["b"])
    assert time.perf_counter() - started < 1  # waited about turn_timeout, not for the holder
    model.release.set()
    holder.join()
    assert model.max_active == 1


def test_lock_is_released_after_an_inference_error() -> None:
    model = FakeModel()
    model.fail_next = True
    reranker, _ = make(model, turn_timeout=0.05)
    with pytest.raises(ValueError):
        reranker.score("q", ["a"])
    assert not reranker._lock.locked()
    assert reranker.score("q", ["a"]) == [1.0]  # not busy: the turn was given back


@pytest.mark.parametrize("output", [[1.0], [1.0, float("nan")]], ids=["short", "nan"])
def test_bad_output_raises_and_releases(output: list[float]) -> None:
    model = FakeModel()
    model.output = output
    reranker, _ = make(model)
    with pytest.raises(RuntimeError):
        reranker.score("q", ["a", "b"])
    assert not reranker._lock.locked()


def test_failed_load_is_not_retried_for_60_seconds() -> None:
    now = [100.0]
    reranker, loader = make(clock=lambda: now[0])
    loader.fail = True
    with pytest.raises(RerankerLoadError):
        reranker.score("q", ["a"])
    assert not reranker._lock.locked()

    loader.fail = False
    now[0] = 159.0
    with pytest.raises(RerankerLoadError):
        reranker.score("q", ["a"])  # within 60 s: fails at once, loader not called
    assert len(loader.calls) == 1

    now[0] = 160.5
    assert reranker.score("q", ["a"]) == [1.0]
    assert len(loader.calls) == 2


def test_load_failure_logs_the_cause_type_once_per_attempt(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = [0.0]
    reranker, loader = make(clock=lambda: now[0])
    loader.fail = True
    with caplog.at_level(logging.WARNING, logger="app.embedding.reranker"):
        for _ in range(3):  # one attempt, then two calls inside the backoff
            with pytest.raises(RerankerLoadError):
                reranker.score("secret question", ["secret chunk"])
        now[0] = 61.0
        with pytest.raises(RerankerLoadError):
            reranker.score("q", ["a"])  # second attempt
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["reranker load failed: OSError"] * 2
    assert "download failed" not in caplog.text and "secret" not in caplog.text


def test_backoff_does_not_wait_for_the_lock() -> None:
    now = [0.0]
    model = FakeModel()
    reranker, loader = make(model, turn_timeout=5, clock=lambda: now[0])
    loader.fail = True
    with pytest.raises(RerankerLoadError):
        reranker.score("q", ["a"])
    reranker._lock.acquire()  # someone holds the turn
    try:
        started = time.perf_counter()
        with pytest.raises(RerankerLoadError):
            reranker.score("q", ["a"])
        assert time.perf_counter() - started < 1
    finally:
        reranker._lock.release()


# --- rerank stage function -------------------------------------------------------------------


def chunk(text: str) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="a.txt",
        page_number=None,
        section=None,
        char_start=0,
        char_end=len(text),
        text=text,
        token_count=3,
    )


class Scores:
    def __init__(self, values: list[float]) -> None:
        self.values = values

    def score(self, query: str, texts: list[str]) -> list[float]:
        return self.values


def test_rerank_sorts_negative_logits_and_breaks_ties_by_id() -> None:
    a, b, c = chunk("a"), chunk("b"), chunk("c")
    got = rerank(Scores([-2.0, 0.5, -2.0]), "q", [a, b, c])
    assert got[0] == (b, 0.5)
    tied = sorted([a, c], key=lambda x: str(x.chunk_id))
    assert [x for x, _ in got[1:]] == tied


def test_rerank_rejects_a_wrong_score_count() -> None:
    with pytest.raises(RuntimeError):
        rerank(Scores([1.0]), "q", [chunk("a"), chunk("b")])
