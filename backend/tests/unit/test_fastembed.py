import threading
import time
from collections.abc import Iterable, Sequence

import numpy as np
import pytest
from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, processors

from app.core.embedding import EMBEDDING_DIM
from app.embedding.fastembed import QUERY_INSTRUCTION, FastEmbedEmbedder, ModelTokenizer


def bert_like_tokenizer(max_length: int = 8, truncate: bool = True) -> Tokenizer:
    vocab = {"[UNK]": 0, "[CLS]": 1, "[SEP]": 2, "hello": 3, "world": 4, "##s": 5, ",": 6}
    unk = "[UNK]"
    tok = Tokenizer(models.WordPiece(vocab, unk_token=unk, max_input_chars_per_word=100))
    tok.normalizer = normalizers.BertNormalizer(lowercase=True)
    tok.pre_tokenizer = pre_tokenizers.BertPreTokenizer()
    tok.post_processor = processors.BertProcessing(("[SEP]", 2), ("[CLS]", 1))
    if truncate:
        tok.enable_truncation(max_length=max_length)  # as FastEmbed configures it
    return tok


def test_counts_include_special_tokens_and_are_never_truncated() -> None:
    source = bert_like_tokenizer(max_length=8)
    tok = ModelTokenizer(source)
    assert tok.max_length == 8
    assert tok.count("") == 2
    assert tok.count("hello world") == 4
    assert tok.count(" ".join(["hello"] * 20)) == 22
    assert len(source.encode(" ".join(["hello"] * 20)).ids) == 8  # the model's copy still truncates


def test_spans_are_character_offsets_without_special_tokens() -> None:
    tok = ModelTokenizer(bert_like_tokenizer())
    assert tok.token_spans("Hello, worlds") == [(0, 5), (5, 6), (7, 12), (12, 13)]


def test_long_word_is_one_unknown_token() -> None:
    tok = ModelTokenizer(bert_like_tokenizer())
    assert tok.token_spans("a" * 150) == [(0, 150)]  # why chunks also need a character cap


def test_tokenizer_without_max_length_is_rejected() -> None:
    with pytest.raises(RuntimeError):
        ModelTokenizer(bert_like_tokenizer(truncate=False))


class FakeModel:
    def __init__(self, dim: int = EMBEDDING_DIM, value: float = 0.5) -> None:
        self.dim = dim
        self.value = value
        self.batch_sizes: list[int] = []

    def embed(self, documents: list[str], batch_size: int) -> Iterable[Sequence[float]]:
        self.batch_sizes.append(batch_size)
        return (np.full(self.dim, self.value) for _ in documents)


class Loader:
    def __init__(self, model: FakeModel, failures: int = 0) -> None:
        self.model = model
        self.failures = failures
        self.calls = 0

    def __call__(self, name: str) -> tuple[FakeModel, Tokenizer]:
        self.calls += 1
        if self.calls <= self.failures:
            raise OSError("download failed")
        return self.model, bert_like_tokenizer()


def test_model_loads_once_and_embeds_in_batches() -> None:
    model = FakeModel()
    loader = Loader(model)
    embedder = FastEmbedEmbedder("bge", batch_size=16, load=loader)
    assert embedder.tokenizer().count("hello") == 3
    vectors = embedder.embed(["a", "b"])
    embedder.embed(["c"])
    assert loader.calls == 1
    assert model.batch_sizes == [16, 16]
    assert len(vectors) == 2 and len(vectors[0]) == EMBEDDING_DIM
    assert vectors[0][0] == 0.5


def test_empty_input_does_not_load_the_model() -> None:
    loader = Loader(FakeModel())
    assert FastEmbedEmbedder("bge", 16, load=loader).embed([]) == []
    assert loader.calls == 0


def test_failed_load_is_retried_on_next_use() -> None:
    loader = Loader(FakeModel(), failures=1)
    embedder = FastEmbedEmbedder("bge", 16, load=loader)
    with pytest.raises(OSError):
        embedder.embed(["a"])
    assert len(embedder.embed(["a"])) == 1
    assert loader.calls == 2


@pytest.mark.parametrize("model", [FakeModel(dim=10), FakeModel(value=float("nan"))])
def test_wrong_dimension_or_non_finite_output_is_rejected(model: FakeModel) -> None:
    with pytest.raises(RuntimeError):
        FastEmbedEmbedder("bge", 16, load=Loader(model)).embed(["a"])


class RecordingModel(FakeModel):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[list[str]] = []

    def embed(self, documents: list[str], batch_size: int) -> Iterable[Sequence[float]]:
        self.inputs.append(list(documents))
        return super().embed(documents, batch_size)


def test_query_gets_the_bge_instruction_and_passages_do_not() -> None:
    model = RecordingModel()
    embedder = FastEmbedEmbedder("bge", 16, load=Loader(model))
    vector = embedder.embed_query("what is x?")
    embedder.embed(["a passage"])
    assert len(vector) == EMBEDDING_DIM
    assert model.inputs == [[QUERY_INSTRUCTION + "what is x?"], ["a passage"]]


class BlockingModel(FakeModel):
    """Document embedding blocks until released; queries go straight through."""

    def __init__(self) -> None:
        super().__init__()
        self.document_started = threading.Event()
        self.release = threading.Event()

    def embed(self, documents: list[str], batch_size: int) -> Iterable[Sequence[float]]:
        if not documents[0].startswith(QUERY_INSTRUCTION):
            self.document_started.set()
            assert self.release.wait(5)
        return super().embed(documents, batch_size)


def test_query_does_not_wait_for_a_document_being_embedded() -> None:
    model = BlockingModel()
    embedder = FastEmbedEmbedder("bge", 16, load=Loader(model))
    document = threading.Thread(target=embedder.embed, args=(["a long document"],))
    document.start()
    try:
        assert model.document_started.wait(5)
        start = time.monotonic()
        assert len(embedder.embed_query("q")) == EMBEDDING_DIM  # while the document is blocked
        assert time.monotonic() - start < 1
        assert document.is_alive()
    finally:
        model.release.set()
        document.join(5)
    assert not document.is_alive()


def test_concurrent_first_calls_load_the_model_once() -> None:
    model = FakeModel()

    def slow_load(name: str) -> tuple[FakeModel, Tokenizer]:
        loader.calls += 1
        time.sleep(0.2)
        return model, bert_like_tokenizer()

    loader = Loader(model)
    embedder = FastEmbedEmbedder("bge", 16, load=slow_load)
    threads = [
        threading.Thread(target=embedder.embed, args=(["doc"],)),
        threading.Thread(target=embedder.embed_query, args=("q",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert loader.calls == 1
    assert len(model.batch_sizes) == 2
