"""FastEmbed implementation of the Embedder interface (bge-small by default).

The model loads lazily, once, on first use: startup and unit tests never download it. A
failed load raises to the caller (that document fails) and is retried on the next call.

The lock guards only the load. Embedding runs outside it (the HF tokenizer's encode and the
onnxruntime session are thread-safe), so a query never waits for a document's embedding.
"""

import threading
from collections.abc import Callable, Iterable, Sequence
from typing import Protocol

import numpy as np
from tokenizers import Tokenizer as HFTokenizer

from app.core.embedding import EMBEDDING_DIM


class _TextModel(Protocol):
    def embed(self, documents: list[str], batch_size: int) -> Iterable[Sequence[float]]: ...


Loader = Callable[[str], tuple[_TextModel, HFTokenizer]]

# bge v1.5 instruction for short-query -> passage retrieval; passages are embedded without it.
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "


class ModelTokenizer:
    """The model's tokenizer with truncation and padding off, so counts are never capped."""

    def __init__(self, source: HFTokenizer) -> None:
        truncation = source.truncation
        if not truncation:
            raise RuntimeError("the embedding tokenizer has no max length")
        self.max_length: int = truncation["max_length"]
        # A copy: the model's own tokenizer must keep truncating for embedding.
        self._tokenizer = HFTokenizer.from_str(source.to_str())
        self._tokenizer.no_truncation()
        self._tokenizer.no_padding()

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        return list(self._tokenizer.encode(text, add_special_tokens=False).offsets)

    def count(self, text: str) -> int:
        return len(self._tokenizer.encode(text).ids)


def _load_fastembed(model_name: str) -> tuple[_TextModel, HFTokenizer]:
    from fastembed import TextEmbedding  # heavy import (onnxruntime): only when first used

    model = TextEmbedding(model_name)
    tokenizer = model.model.tokenizer  # type: ignore[attr-defined]  # no public accessor
    if tokenizer is None:
        raise RuntimeError("FastEmbed model loaded without a tokenizer")
    return model, tokenizer


class FastEmbedEmbedder:
    def __init__(self, model_name: str, batch_size: int, load: Loader = _load_fastembed) -> None:
        self._model_name = model_name
        self._batch_size = batch_size
        self._load = load
        self._lock = threading.Lock()
        self._model: _TextModel | None = None
        self._tokenizer: ModelTokenizer | None = None

    def _ensure_loaded(self) -> tuple[_TextModel, ModelTokenizer]:
        with self._lock:
            if self._model is None or self._tokenizer is None:
                model, tokenizer = self._load(self._model_name)
                self._tokenizer = ModelTokenizer(tokenizer)
                self._model = model
            return self._model, self._tokenizer

    def tokenizer(self) -> ModelTokenizer:
        return self._ensure_loaded()[1]

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model, _ = self._ensure_loaded()
        vectors = np.asarray(list(model.embed(texts, batch_size=self._batch_size)), dtype=float)
        if vectors.shape != (len(texts), EMBEDDING_DIM) or not np.isfinite(vectors).all():
            raise RuntimeError(f"unexpected embedding output of shape {vectors.shape}")
        return vectors.tolist()

    def embed_query(self, text: str) -> list[float]:
        # FastEmbed's query_embed adds no instruction for bge, so it is added here.
        return self.embed([QUERY_INSTRUCTION + text])[0]
