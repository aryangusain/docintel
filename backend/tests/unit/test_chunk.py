import re

import pytest

from app.core.errors import InvalidDocumentError
from app.ingestion.chunk import MAX_CHARS_PER_TOKEN, ChunkDraft, chunk_document
from app.ingestion.parse import SECTION_SEPARATOR, TOO_LONG, ParsedDocument, Section

NO_CAP = 10_000

# Like WordPiece on a whole word: any run of word characters is ONE token, however long
# (bge maps words over 100 chars to a single [UNK]). Zero-width spaces are dropped.
_TOKEN = re.compile(r"\w+|[^\w\s​]")


class FakeTokenizer:
    def __init__(self, max_length: int = 512, specials: int = 2) -> None:
        self.max_length = max_length
        self.specials = specials

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        return [m.span() for m in _TOKEN.finditer(text)]

    def count(self, text: str) -> int:
        return len(self.token_spans(text)) + self.specials


class DriftTokenizer(FakeTokenizer):
    """Counts more tokens for a whole slice than its spans suggest (re-tokenization drift)."""

    def count(self, text: str) -> int:
        n = len(self.token_spans(text))
        return n + n // 4 + self.specials


def make_parsed(blocks: list[tuple[str, int | None, str | None]]) -> ParsedDocument:
    text, sections, offset = "", [], 0
    for body, page, heading in blocks:
        if text:
            text += SECTION_SEPARATOR
            offset += len(SECTION_SEPARATOR)
        text += body
        sections.append(Section(offset, offset + len(body), page, heading))
        offset += len(body)
    return ParsedDocument(text, tuple(sections), None, None)


def words(n: int, prefix: str = "w") -> str:
    lines, line = [], []
    for i in range(n):
        line.append(f"{prefix}{i}")
        if len(line) == 9:
            lines.append(" ".join(line) + ".")
            line = []
    if line:
        lines.append(" ".join(line))
    return "\n".join(lines)


def check_invariants(
    parsed: ParsedDocument, chunks: list[ChunkDraft], tokenizer: FakeTokenizer, limit: int
) -> None:
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert parsed.text[c.char_start : c.char_end] == c.text
        assert c.text == c.text.strip() and c.text
        assert tokenizer.count(c.text) <= limit
        assert c.token_count == tokenizer.count(c.text) - tokenizer.specials > 0
        owners = [s for s in parsed.sections if s.start <= c.char_start and c.char_end <= s.end]
        assert len(owners) == 1, "chunk crosses a section boundary"
        assert (c.page_number, c.section) == (owners[0].page_number, owners[0].heading)


def test_offsets_slice_exactly_and_chunks_stay_in_their_section() -> None:
    parsed = make_parsed(
        [(words(300, "a"), 1, None), (words(5, "b"), 2, None), (words(130, "c"), 3, None)]
    )
    tok = FakeTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=64, overlap=8, max_chunks=NO_CAP)
    check_invariants(parsed, chunks, tok, 64)
    assert {c.page_number for c in chunks} == {1, 2, 3}
    assert all(c.text.startswith(("a", "b", "c")) for c in chunks)


def test_special_tokens_count_against_the_limit_and_model_max_caps_size() -> None:
    parsed = make_parsed([(words(500), None, "Intro")])
    tok = FakeTokenizer(max_length=40, specials=2)
    chunks = chunk_document(parsed, tok, chunk_size=512, overlap=4, max_chunks=NO_CAP)
    check_invariants(parsed, chunks, tok, 40)
    # Full windows use at least the last quarter of the 38-token budget (soft break).
    assert all(tok.count(c.text) >= 30 for c in chunks[:-1])


def test_consecutive_chunks_overlap_starting_at_a_word() -> None:
    parsed = make_parsed([(words(200), None, None)])
    tok = FakeTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=50, overlap=10, max_chunks=NO_CAP)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start < prev.char_end
        assert parsed.text[nxt.char_start - 1].isspace()
    covered = set()
    for c in chunks:
        covered.update(range(c.char_start, c.char_end))
    assert all(i in covered for i, ch in enumerate(parsed.text) if not ch.isspace())


def test_huge_unbroken_word_is_split_at_the_character_cap() -> None:
    word = "a" * 20_000  # one token for the tokenizer
    parsed = make_parsed([(word, None, None)])
    tok = FakeTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=16, overlap=2, max_chunks=NO_CAP)
    check_invariants(parsed, chunks, tok, 16)
    assert max(len(c.text) for c in chunks) <= MAX_CHARS_PER_TOKEN * 16
    assert "".join(c.text for c in chunks) == word


def test_short_title_line_does_not_make_a_tiny_chunk() -> None:
    parsed = make_parsed([("Title\n" + " ".join(f"w{i}" for i in range(200)), None, None)])
    tok = FakeTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=42, overlap=4, max_chunks=NO_CAP)
    assert tok.count(chunks[0].text) - 2 >= 30  # break only searched in the last quarter
    assert chunks[0].text.startswith("Title\nw0")


def test_prefers_a_newline_in_the_last_quarter() -> None:
    body = " ".join(f"w{i}" for i in range(37)) + "\n" + " ".join(f"x{i}" for i in range(50))
    parsed = make_parsed([(body, None, None)])
    chunks = chunk_document(parsed, FakeTokenizer(), chunk_size=42, overlap=4, max_chunks=NO_CAP)
    assert chunks[0].text.endswith("w36")


def test_retokenization_drift_still_fits_the_limit() -> None:
    parsed = make_parsed([(words(400), None, None)])
    tok = DriftTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=40, overlap=4, max_chunks=NO_CAP)
    assert chunks
    assert all(tok.count(c.text) <= 40 for c in chunks)
    assert all(parsed.text[c.char_start : c.char_end] == c.text for c in chunks)


def test_sections_without_model_tokens_give_no_chunks() -> None:
    parsed = make_parsed([("​​​", None, None)])
    assert (
        chunk_document(parsed, FakeTokenizer(), chunk_size=32, overlap=4, max_chunks=NO_CAP) == []
    )


def test_short_section_is_one_chunk() -> None:
    parsed = make_parsed([("Hello, world.", 7, None)])
    [chunk] = chunk_document(parsed, FakeTokenizer(), chunk_size=32, overlap=4, max_chunks=NO_CAP)
    assert (chunk.text, chunk.page_number, chunk.token_count) == ("Hello, world.", 7, 4)


def test_overlap_not_below_budget_is_rejected() -> None:
    parsed = make_parsed([("text", None, None)])
    with pytest.raises(ValueError):
        chunk_document(
            parsed, FakeTokenizer(max_length=10), chunk_size=512, overlap=8, max_chunks=NO_CAP
        )


def test_sparse_text_overlap_never_starts_before_the_chunk_midpoint() -> None:
    # The character cap leaves ~65 tokens per chunk here, so a 64-token overlap alone
    # would advance only a token or two per chunk.
    text = ("a" + " " * 62) * 2000
    parsed = make_parsed([(text.strip(), None, None)])
    tok = FakeTokenizer()
    chunks = chunk_document(parsed, tok, chunk_size=512, overlap=64, max_chunks=NO_CAP)
    check_invariants(parsed, chunks, tok, 512)
    for prev, nxt in zip(chunks, chunks[1:], strict=False):
        assert nxt.char_start >= prev.char_start + (prev.char_end - prev.char_start) / 2
        assert nxt.char_start < prev.char_end  # still overlapping
    assert len(chunks) <= 2 * len(text) // (MAX_CHARS_PER_TOKEN * 512) + 2


class CountingTokenizer(FakeTokenizer):
    def __init__(self) -> None:
        super().__init__()
        self.span_calls = 0

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        self.span_calls += 1
        return super().token_spans(text)


def test_stops_as_soon_as_max_chunks_is_exceeded() -> None:
    parsed = make_parsed([(words(20_000), None, None)])  # hundreds of chunks uncapped
    tok = CountingTokenizer()
    with pytest.raises(InvalidDocumentError) as exc:
        chunk_document(parsed, tok, chunk_size=64, overlap=8, max_chunks=3)
    assert str(exc.value) == TOO_LONG
    # Per chunk: window spans + slice count; plus count("") twice. 4 chunks, not hundreds.
    assert tok.span_calls <= 2 * 4 + 2


def test_exactly_max_chunks_is_allowed() -> None:
    parsed = make_parsed([(words(200), None, None)])
    total = len(
        chunk_document(parsed, FakeTokenizer(), chunk_size=64, overlap=8, max_chunks=NO_CAP)
    )
    capped = chunk_document(parsed, FakeTokenizer(), chunk_size=64, overlap=8, max_chunks=total)
    assert len(capped) == total
