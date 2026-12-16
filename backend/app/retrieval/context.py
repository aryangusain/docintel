"""Context assembly: drop duplicate chunks, then fit a token budget.

Dedup walks the list best first and drops chunk B if it duplicates a chunk A already kept:

1. Same document, page and section with overlapping character ranges: B is a duplicate only if
   its range lies inside A's. Neighbors that merely overlap are the normal chunking overlap and
   are always kept, however short B is.
2. Otherwise, compare tokens (casefolded): words with contractions kept whole ("can't" is one
   token) and every symbol as its own token ("-", "<", "%"), so punctuation is not ignored:
   - identical or fully contained (B's words occur in order inside A's): duplicate;
   - near-copy: at least 90% of B's 5-word sequences appear in A, AND no 5-word sequence
     holding a digit or a negation word differs, checked both ways (B's against A, and A's
     against B within the part of A that B copies). Negations are not, no, never, without,
     except, cannot and any word ending in "n't". So "20 days" / "25 days", "must" / "must
     not", "can" / "can't", "5" / "-5" or "< 5 bar" / "> 5 bar" is never hidden;
   - B with fewer than 5 words is a duplicate only if fully contained;
   - B with no tokens at all is a duplicate only if its stripped text is identical.

Known limit: near-copies that differ only in ordinary words ("serviced monthly" / "serviced
weekly") are still dropped. Catching those would need meaning, not token rules.
"""

import re
from collections.abc import Sequence

from app.core.retrieval import RetrievedChunk

SHINGLE_WORDS = 5
NEAR_COPY_SHARE = 0.9
NEGATIONS = frozenset({"not", "no", "never", "without", "except", "cannot"})

# Words with contractions whole (straight or curly apostrophe), and each symbol as a token.
_WORD = re.compile(r"\w+(?:['’]\w+)*|[^\w\s]")
type _Shingle = tuple[str, ...]


def dedup(chunks: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
    """The chunks in order, without duplicates of a higher-ranked kept chunk."""
    kept: list[tuple[RetrievedChunk, list[str]]] = []
    for chunk in chunks:
        words = _words(chunk.text)
        if not any(_is_duplicate(chunk, words, a, a_words) for a, a_words in kept):
            kept.append((chunk, words))
    return [chunk for chunk, _ in kept]


def apply_budget(chunks: Sequence[RetrievedChunk], budget: int) -> list[RetrievedChunk]:
    """The longest prefix within ``budget`` tokens; whole chunks only, never fewer than one."""
    kept: list[RetrievedChunk] = []
    used = 0
    for chunk in chunks:
        if kept and used + chunk.token_count > budget:
            break
        kept.append(chunk)
        used += chunk.token_count
    return kept


def _is_duplicate(
    b: RetrievedChunk, b_words: list[str], a: RetrievedChunk, a_words: list[str]
) -> bool:
    same_place = (b.document_id, b.page_number, b.section) == (
        a.document_id,
        a.page_number,
        a.section,
    )
    if same_place and b.char_start < a.char_end and a.char_start < b.char_end:
        if a.char_start <= b.char_start and b.char_end <= a.char_end:
            return True  # B's range inside A's
        if not (b.char_start <= a.char_start and a.char_end <= b.char_end):
            return False  # neighbors overlapping by the chunking overlap
        # A's range inside B's: B has more text; decide by the text rules below.
    if not b_words:
        return b.text.strip() == a.text.strip()
    if _contains(a_words, b_words):
        return True
    if len(b_words) < SHINGLE_WORDS:
        return False
    b_shingles = _shingles(b_words)
    a_positions = _shingle_positions(a_words)
    shared = [a_positions[s] for s in b_shingles if s in a_positions]
    if len(shared) < NEAR_COPY_SHARE * len(b_shingles):
        return False
    if any(s not in a_positions for s in b_shingles if _sensitive(s)):
        return False
    # A's sensitive sequences, only within the part of A that B copies (A may be much longer).
    first = min(min(p) for p in shared)
    last = max(max(p) for p in shared)
    return not any(
        _sensitive(s) and s not in b_shingles and any(first <= p <= last for p in positions)
        for s, positions in a_positions.items()
    )


def _words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


def _contains(outer: list[str], inner: list[str]) -> bool:
    # \w+ words hold no spaces, so a space-joined substring test matches whole words in order.
    return f" {' '.join(inner)} " in f" {' '.join(outer)} "


def _shingles(words: list[str]) -> set[_Shingle]:
    return {tuple(words[i : i + SHINGLE_WORDS]) for i in range(len(words) - SHINGLE_WORDS + 1)}


def _shingle_positions(words: list[str]) -> dict[_Shingle, list[int]]:
    positions: dict[_Shingle, list[int]] = {}
    for i in range(len(words) - SHINGLE_WORDS + 1):
        positions.setdefault(tuple(words[i : i + SHINGLE_WORDS]), []).append(i)
    return positions


def _sensitive(shingle: _Shingle) -> bool:
    return any(
        w in NEGATIONS or w.endswith(("n't", "n’t")) or any(ch.isdigit() for ch in w)
        for w in shingle
    )
