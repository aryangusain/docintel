"""Cross-encoder reranking stage.

Known limitation: FastEmbed truncates ``[CLS] question [SEP] chunk [SEP]`` to 512 tokens from
the chunk's end, so a long chunk's tail does not count toward its score (Gemini still receives
the whole chunk). Measured on 234 chunks from 7 documents, 67 of them full-size (>= 480 of 510
tokens; 3 dense PDFs added after a first run that had none). Chunks losing text that the next
chunk does NOT repeat, as a share of all chunks: 1.7% for 10-token questions, 3.8% for 25,
8.1% for 60 and 47% for 120 (beyond ~60 tokens the 64-token overlap no longer covers the loss).
Up to 25 tokens, every unrepeated loss is a page's or section's last chunk. Fix if this matters
(e.g. long questions): score a head and a tail window and take the max.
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
