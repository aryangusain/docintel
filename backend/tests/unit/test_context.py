import uuid
from uuid import UUID

import pytest

from app.core.retrieval import RetrievedChunk
from app.retrieval.context import apply_budget, dedup

DOC = uuid.uuid4()


def chunk(
    text: str,
    *,
    doc: UUID | None = None,
    page: int | None = None,
    section: str | None = None,
    start: int | None = None,
    tokens: int = 10,
) -> RetrievedChunk:
    # Distinct far-apart ranges by default, so only the text rules apply.
    char_start = start if start is not None else uuid.uuid4().int % 10**6 * 10**4
    return RetrievedChunk(
        chunk_id=uuid.uuid4(),
        document_id=doc or uuid.uuid4(),
        filename="a.txt",
        page_number=page,
        section=section,
        char_start=char_start,
        char_end=char_start + len(text),
        text=text,
        token_count=tokens,
    )


def letters(i: int) -> str:
    out = ""
    while True:
        i, r = divmod(i, 26)
        out = chr(97 + r) + out
        if i == 0:
            return out


def words(prefix: str, n: int) -> str:
    """Distinct filler words with no digits (a digit would make every sequence sensitive)."""
    return " ".join(f"{prefix}{letters(i)}" for i in range(n))


HEAD, TAIL = words("alpha", 120), words("omega", 120)


def kept(*chunks: RetrievedChunk) -> list[RetrievedChunk]:
    return dedup(list(chunks))


# --- identical, contained, near-copy -----------------------------------------------------------


def test_identical_text_is_dropped_even_with_other_case_and_spacing() -> None:
    a = chunk(f"{HEAD} {TAIL}")
    b = chunk(f"  {HEAD.upper()}\n\n{TAIL}  ")
    assert kept(a, b) == [a]


def test_fully_contained_text_is_dropped_but_not_the_container() -> None:
    a, b = chunk(f"{HEAD} {TAIL}"), chunk(TAIL)
    assert kept(a, b) == [a]
    assert kept(b, a) == [b, a]  # a holds more text than b


def test_near_copy_with_one_ordinary_word_changed_is_dropped() -> None:
    a = chunk(f"{HEAD} the pump is serviced monthly by staff {TAIL}")
    b = chunk(f"{HEAD} the pump is serviced monthly by engineers {TAIL}")
    assert kept(a, b) == [a]


def test_near_copy_with_the_same_numbers_is_dropped() -> None:
    a = chunk(f"{HEAD} leave is 20 days per year for staff {TAIL}")
    b = chunk(f"{HEAD} leave is 20 days per year for employees {TAIL}")
    assert kept(a, b) == [a]


def test_below_90_percent_is_kept() -> None:
    a = chunk(f"{HEAD} {TAIL}")
    b = chunk(f"{HEAD} {words('beta', 40)}")
    assert kept(a, b) == [a, b]


# --- conflicting values are never hidden --------------------------------------------------


@pytest.mark.parametrize("swap", [False, True], ids=["20-first", "25-first"])
def test_20_days_vs_25_days_both_kept_even_when_both_numbers_appear_elsewhere(swap: bool) -> None:
    # "20" and "25" are in both chunks, so a check on single digit words would pass.
    common = "the carry over limit is 25 days and the notice period is 20 days"
    a = chunk(f"{HEAD} annual leave is 20 days per year {common} {TAIL}")
    b = chunk(f"{HEAD} annual leave is 25 days per year {common} {TAIL}")
    first, second = (b, a) if swap else (a, b)
    assert kept(first, second) == [first, second]


@pytest.mark.parametrize("swap", [False, True], ids=["must-first", "must-not-first"])
def test_must_vs_must_not_both_kept_in_both_orders(swap: bool) -> None:
    a = chunk(f"{HEAD} visitors must sign the safety register on arrival {TAIL}")
    b = chunk(f"{HEAD} visitors must not sign the safety register on arrival {TAIL}")
    first, second = (b, a) if swap else (a, b)
    assert kept(first, second) == [first, second]


@pytest.mark.parametrize("word", ["no", "never", "without", "except", "cannot"])
def test_other_negations_are_checked_too(word: str) -> None:
    a = chunk(f"{HEAD} access is granted to contractors on site {TAIL}")
    b = chunk(f"{HEAD} access is granted {word} contractors on site {TAIL}")
    assert kept(a, b) == [a, b]
    assert kept(b, a) == [b, a]


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("operators can restart the unit", "operators can't restart the unit"),
        ("operators can restart the unit", "operators can’t restart the unit"),  # curly
        ("the warranty does cover water damage", "the warranty doesn't cover water damage"),
        ("store it at 5 degrees overnight", "store it at -5 degrees overnight"),
        ("keep the pressure < 5 bar at all times", "keep the pressure > 5 bar at all times"),
        ("the surcharge is 5 % of the total", "the surcharge is 5 $ of the total"),
    ],
    ids=["cant", "cant-curly", "doesnt", "minus", "lt-gt", "percent-dollar"],
)
@pytest.mark.parametrize("swap", [False, True], ids=["left-first", "right-first"])
def test_contractions_and_symbols_are_not_ignored(left: str, right: str, swap: bool) -> None:
    a, b = chunk(f"{HEAD} {left} {TAIL}"), chunk(f"{HEAD} {right} {TAIL}")
    first, second = (b, a) if swap else (a, b)
    assert kept(first, second) == [first, second]


def test_known_limit_ordinary_word_changes_are_still_dropped() -> None:
    a = chunk(f"{HEAD} the filter is serviced monthly {TAIL}")
    b = chunk(f"{HEAD} the filter is serviced weekly {TAIL}")
    assert kept(a, b) == [a]


def test_longer_a_with_numbers_outside_the_copied_part_still_drops_b() -> None:
    # A's own numbers far from what B copies must not keep a real near-copy alive.
    a = chunk(f"{words('intro', 60)} version 7 released 2026 {HEAD} by staff {TAIL}")
    b = chunk(f"{HEAD} by engineers {TAIL}")
    assert kept(a, b) == [a]


# --- position rules -------------------------------------------------------------------------


def test_overlapping_neighbors_are_kept_even_a_short_tail_chunk() -> None:
    # B = A's last 64 words + 2 new ones: 96% of B's sequences are in A, yet it is the normal
    # chunking overlap of the same document, page and section.
    a_text = words("alpha", 300)
    tail = " ".join(a_text.split()[-64:])
    a = chunk(a_text, doc=DOC, page=3, section="S", start=0)
    b_start = a.char_end - len(tail)
    b = chunk(f"{tail} final words", doc=DOC, page=3, section="S", start=b_start)
    assert kept(a, b) == [a, b]


@pytest.mark.parametrize(("page", "section"), [(4, "S"), (3, "Other")])
def test_overlapping_ranges_elsewhere_are_not_exempt(page: int, section: str) -> None:
    a_text = words("alpha", 300)
    tail = " ".join(a_text.split()[-64:])
    a = chunk(a_text, doc=DOC, page=3, section="S", start=0)
    b = chunk(f"{tail} final words", doc=DOC, page=page, section=section, start=a.char_end - 10)
    assert kept(a, b) == [a]  # judged by text: a near-copy


def test_nested_range_in_the_same_place_is_dropped() -> None:
    a = chunk(words("alpha", 100), doc=DOC, page=1, section=None, start=0)
    b = chunk("anything at all", doc=DOC, page=1, section=None, start=10)
    assert kept(a, b) == [a]


# --- short and wordless chunks ----------------------------------------------------------------


def test_fewer_than_5_words_only_when_contained() -> None:
    a = chunk(HEAD)
    assert kept(a, chunk("alphad alphae")) == [a]
    other = chunk("alphad zulu")
    assert kept(a, other) == [a, other]


def test_wordless_chunk_only_when_stripped_text_is_identical() -> None:
    a, same, other = chunk(" --- | --- "), chunk("--- | ---\n"), chunk("*** | ***")
    assert kept(a, same, other) == [a, other]


def test_compares_with_kept_chunks_only_and_keeps_order() -> None:
    a, b, c = chunk(HEAD), chunk(TAIL), chunk(HEAD)
    assert kept(a, b, c) == [a, b]
    assert dedup([]) == []


# --- token budget -----------------------------------------------------------------------------


def test_budget_drops_whole_chunks_from_the_bottom() -> None:
    cs = [chunk(f"c{i}", tokens=t) for i, t in enumerate([400, 300, 200, 100])]
    assert apply_budget(cs, 700) == cs[:2]
    assert apply_budget(cs, 899) == cs[:2]  # 400+300+200 = 900 > 899; c3 is not skipped to
    assert apply_budget(cs, 1000) == cs


def test_budget_always_keeps_the_first_chunk() -> None:
    big = chunk("big", tokens=510)
    assert apply_budget([big, chunk("x", tokens=1)], 100) == [big]
    assert apply_budget([], 100) == []
