"""Embedding-model interfaces shared by ingestion/ and retrieval/.

The implementation lives in ``app.embedding``; only ``app.main`` wires it in.
"""

from typing import Protocol

# Must match chunks.embedding extensions.vector(384) in 001_init.sql.
EMBEDDING_DIM = 384


class Tokenizer(Protocol):
    """The embedding model's own tokenizer, with truncation and padding off."""

    max_length: int  # the model's limit, special tokens included (512 for bge-small)

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        """``(start, end)`` character offsets of each token in ``text``, no special tokens."""
        ...

    def count(self, text: str) -> int:
        """Tokens the model sees for ``text``, special tokens included."""
        ...


class Embedder(Protocol):
    def tokenizer(self) -> Tokenizer:
        """The model's tokenizer (loads the model on first use)."""
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        """One EMBEDDING_DIM vector per text, in order (loads the model on first use)."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """One EMBEDDING_DIM vector for a search query, with the model's query instruction."""
        ...
