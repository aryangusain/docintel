"""Structure-aware chunking: token-sized windows that never cross a page or heading section.

Every chunk satisfies ``parsed.text[char_start:char_end] == text`` and, once the model adds
its special tokens, fits the embedding model's limit, so nothing is silently truncated.
"""

from dataclasses import dataclass

from app.core.embedding import Tokenizer
from app.ingestion.parse import ParsedDocument

# WordPiece maps any word over 100 chars to ONE [UNK] token, so a token count alone does not
# bound a chunk's size: chunks are also capped at this many characters per configured token.
MAX_CHARS_PER_TOKEN = 8
# A newline or whitespace break is only taken in the last quarter of a window, so a short
# title line cannot produce a tiny chunk.
BREAK_SEARCH_FRACTION = 0.25


@dataclass(frozen=True)
class ChunkDraft:
    chunk_index: int
    page_number: int | None
    section: str | None
    char_start: int  # inclusive offset into the cleaned full-document text
    char_end: int  # exclusive
    text: str
    token_count: int  # without special tokens


def chunk_document(
    parsed: ParsedDocument, tokenizer: Tokenizer, *, chunk_size: int, overlap: int
) -> list[ChunkDraft]:
    limit = min(chunk_size, tokenizer.max_length)
    specials = tokenizer.count("")
    budget = limit - specials
    if budget <= overlap:
        raise ValueError("chunk size minus special tokens must exceed the overlap")

    drafts: list[ChunkDraft] = []
    for section in parsed.sections:
        for start, end, tokens in _section_chunks(
            parsed.text,
            section.start,
            section.end,
            tokenizer,
            limit=limit,
            budget=budget,
            overlap=overlap,
            max_chars=MAX_CHARS_PER_TOKEN * chunk_size,
        ):
            drafts.append(
                ChunkDraft(
                    chunk_index=len(drafts),
                    page_number=section.page_number,
                    section=section.heading,
                    char_start=start,
                    char_end=end,
                    text=parsed.text[start:end],
                    token_count=tokens,
                )
            )
    return drafts


def _section_chunks(
    text: str,
    start: int,
    end: int,
    tokenizer: Tokenizer,
    *,
    limit: int,
    budget: int,
    overlap: int,
    max_chars: int,
) -> list[tuple[int, int, int]]:
    """``(char_start, char_end, token_count)`` of each chunk within ``text[start:end]``."""
    chunks: list[tuple[int, int, int]] = []
    specials = tokenizer.count("")
    pos = start
    while pos < end:
        while pos < end and text[pos].isspace():
            pos += 1
        if pos >= end:
            break
        # Tokenize at most max_chars at a time: bounds the work and the chunk's size.
        window_end = min(end, pos + max_chars)
        window = text[pos:window_end]
        spans = tokenizer.token_spans(window)
        if not spans:  # nothing the model reads (e.g. only zero-width characters)
            pos = window_end
            continue

        last_in_section = len(spans) <= budget and window_end == end
        if len(spans) > budget:
            cut = spans[budget - 1][1]
        elif window_end < end:
            cut = len(window)  # hard character cap, possibly inside one huge [UNK] word
        else:
            cut = spans[-1][1]
        if not last_in_section:
            cut = _soft_break(window, cut)

        cut = len(window[:cut].rstrip())
        # Re-tokenizing a slice can differ from the slice of tokens: shrink until it fits.
        tokens = tokenizer.count(window[:cut])
        while tokens > limit:
            cut = max((e for _, e in spans if e < cut), default=0)
            cut = len(window[:cut].rstrip())
            if cut <= 0:
                raise ValueError("a single token exceeds the model limit")
            tokens = tokenizer.count(window[:cut])

        if tokens > specials:
            chunks.append((pos, pos + cut, tokens - specials))
        if last_in_section and cut >= spans[-1][1]:
            break
        pos += max(1, _next_start(spans, cut, overlap))
    return chunks


def _soft_break(window: str, cut: int) -> int:
    """Move ``cut`` back to the last newline, else whitespace, in the window's last quarter."""
    floor = max(1, int(cut * (1 - BREAK_SEARCH_FRACTION)))
    region = window[floor:cut]
    for pattern in ("\n", " ", "\t"):
        index = region.rfind(pattern)
        if index >= 0:
            return floor + index  # floor >= 1, so the chunk is never empty
    return cut


def _next_start(spans: list[tuple[int, int]], cut: int, overlap: int) -> int:
    """Window offset where the next chunk starts: ``overlap`` tokens back, at a word start."""
    inside = sum(1 for _, e in spans if e <= cut)  # whole tokens in this chunk
    index = inside - overlap
    if index < 1:
        return cut
    # Snap forward to a word start so the overlap never begins mid-word.
    while index < inside and spans[index][0] == spans[index - 1][1]:
        index += 1
    return spans[index][0] if index < inside else cut
