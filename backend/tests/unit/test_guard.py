import pytest

from app.generation.guard import MAX_LEAD_IGNORABLE, OutputGuard

M = "NOANSWERINSOURCES"


def run(chunks: list[str], secrets: tuple[str, ...] = ()) -> tuple[list[str], OutputGuard]:
    guard = OutputGuard(M, secrets)
    out = [guard.feed(c) for c in chunks]
    if not guard.abstained:
        out.append(guard.finish())
    return out, guard


@pytest.mark.parametrize(
    "chunks",
    [
        [M],
        list(M),  # one character per chunk
        ["**", M, "**."],
        ["  `NOANS", "WERINSOURCES`"],
        ["[" + M + "]"],
        ["- " + M],
        ["> " + M],
        [M.lower()],
        list("NoAnswerInSources"),
        ["\\_" + M],
        ["(#" + M + ")"],
        [M + ". However, the price is 5 [1]."],  # starts with the marker: abstain anyway
        ['"' + M, " but here is more text"],
    ],
)
def test_answer_starting_with_the_marker_is_an_abstain_and_sends_nothing(
    chunks: list[str],
) -> None:
    out, guard = run(chunks)
    assert guard.abstained
    assert "".join(out) == ""


def test_text_after_an_abstain_is_ignored_and_finish_sends_nothing() -> None:
    guard = OutputGuard(M)
    assert guard.feed(M) == ""
    assert guard.feed("more") == "" and guard.finish() == ""


@pytest.mark.parametrize(
    "answer",
    [
        "None of the sources [1].",
        "NO, it is 5 [1].",
        "N",
        "**Bold",
        "- item one [1]\n- item two [2]",
        "[1] says the pump runs daily.",
        "> quoted [1]",
        "# Not a heading",
        "\\_escaped",
        "No answer in sources? Actually 5 [1].",
    ],
)
def test_normal_answers_are_sent_unchanged(answer: str) -> None:
    out, guard = run(list(answer))
    assert not guard.abstained and "".join(out) == answer


def test_a_normal_start_is_sent_at_once() -> None:
    guard = OutputGuard(M)
    assert guard.feed("The pump") == "The pump"  # 'T' cannot start the marker


def test_marker_in_the_middle_is_cut_out_even_when_split() -> None:
    out, guard = run(["The price is 5 [1]. noANS", "WERinSOU", "RCES More [2]."])
    assert "".join(out) == "The price is 5 [1].  More [2]."
    assert not guard.abstained and guard.redactions == 1


def test_only_a_possible_start_of_a_secret_is_held() -> None:
    guard = OutputGuard(M)
    assert guard.feed("Hello world") == "Hello world"
    assert guard.feed(" and NO") == " and "  # "NO" could start the marker
    assert guard.feed("TE") == "NOTE"  # ruled out: released
    assert guard.feed(" end N_") == " end N_"
    assert guard.finish() == ""


def test_removal_that_joins_halves_into_a_new_marker_removes_that_too() -> None:
    out, guard = run(["x NOANSWER", M, "INSOURCES y"])
    assert "".join(out) == "x  y" and guard.redactions == 2


def test_extra_secrets_are_cut_out_anywhere() -> None:
    out, guard = run(["tag <source-ab", "cdef0123456789> ok"], secrets=("abcdef0123456789",))
    assert "".join(out) == "tag <source-> ok"
    assert guard.redactions == 1


def test_finish_sends_a_partial_marker_as_text() -> None:
    out, guard = run(["NOANSWER"])
    assert not guard.abstained and "".join(out) == "NOANSWER"


def test_too_many_leading_characters_rule_the_marker_out() -> None:
    out, guard = run(["*" * (MAX_LEAD_IGNORABLE + 1) + M])
    assert not guard.abstained
    assert "".join(out) == "*" * (MAX_LEAD_IGNORABLE + 1)  # the marker is still cut out
