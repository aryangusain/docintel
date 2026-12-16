"""Cross-encoder reranking stage.

Known limitation: FastEmbed truncates ``[CLS] question [SEP] chunk [SEP]`` to 512 tokens from
the chunk's end, so a long chunk's tail does not count toward its score (Gemini still receives
the whole chunk). Measured on a 46-chunk corpus with NO full-size chunks: 0% of chunks lose text
for 10- and 25-token questions; 6.5% (60 tokens) and 50% (120 tokens) lose text that the next
chunk does not repeat, all of them a page's or section's last chunk. Dense documents with
510-token chunks lose about question+1 tokens per section-final chunk even for short questions.
Fix if measured on such a corpus: score a head and a tail window and take the max.
"""

from collections.abc import Sequence

from app.core.retrieval import Reranker, RetrievedChunk


def rerank(
    reranker: Reranker, question: str, candidates: Sequence[RetrievedChunk]
) -> list[tuple[RetrievedChunk, float]]:
    """Candidates with their logits, best first; ties by chunk id. Exceptions propagate."""
    scores = reranker.score(question, [c.text for c in candidates])
    if len(scores) != len(candidates):
        raise RuntimeError(f"{len(scores)} reranker scores for {len(candidates)} candidates")
    pairs = list(zip(candidates, scores, strict=True))
    return sorted(pairs, key=lambda p: (-p[1], str(p[0].chunk_id)))
