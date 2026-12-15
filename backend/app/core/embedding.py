"""Embedding-model interfaces shared by ingestion/ and (later) retrieval/.

The implementation lives in ``app.embedding``; only ``app.main`` wires it in.
"""

from typing import Protocol


class Tokenizer(Protocol):
    """The embedding model's own tokenizer, with truncation and padding off."""

    max_length: int  # the model's limit, special tokens included (512 for bge-small)

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        """``(start, end)`` character offsets of each token in ``text``, no special tokens."""
        ...

    def count(self, text: str) -> int:
        """Tokens the model sees for ``text``, special tokens included."""
        ...
