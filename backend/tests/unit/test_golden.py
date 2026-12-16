import hashlib
import json
from pathlib import Path

import pytest

from app.evaluation.golden import GoldenValidationError, load_golden

REAL = Path(__file__).resolve().parents[3] / "eval/golden_dataset.jsonl"

ANSWERABLE = {
    "id": "DI-001",
    "category": "exact_match",
    "question": "q",
    "expected_answer": "a",
    "answerable": True,
    "expected_sources": [{"file": "a.pdf", "page": 1, "evidence": "text"}],
    "related_context": [],
}
UNANSWERABLE = {
    "id": "DI-002",
    "category": "unanswerable",
    "question": "q",
    "expected_answer": "not in the corpus",
    "answerable": False,
    "expected_sources": [],
    "related_context": [],
    "unanswerable_type": "off_topic",
    "expected_rejection_stage": "retrieval_threshold",
}


def write(tmp_path: Path, *rows: dict) -> Path:
    path = tmp_path / "golden.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def errors(tmp_path: Path, *rows: dict) -> list[str]:
    with pytest.raises(GoldenValidationError) as exc:
        load_golden(write(tmp_path, *rows))
    return exc.value.errors


def test_valid_rows_load_with_counts_and_hash(tmp_path: Path) -> None:
    path = write(tmp_path, ANSWERABLE, UNANSWERABLE)
    golden = load_golden(path)
    assert golden.sha256 == hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert golden.counts() == {
        "questions": 2,
        "answerable": 1,
        "unanswerable": 1,
        "by_category": {"exact_match": 1, "unanswerable": 1},
    }
    assert [i.id for i in golden.answerable] == ["DI-001"]
    assert golden.source_files() == {"a.pdf"}


def test_lf_and_crlf_copies_give_the_same_hash(tmp_path: Path) -> None:
    body = "".join(json.dumps(r) + "\n" for r in (ANSWERABLE, UNANSWERABLE)).encode()
    lf, crlf = tmp_path / "lf.jsonl", tmp_path / "crlf.jsonl"
    lf.write_bytes(body)  # bytes: write_text would turn \n into CRLF on Windows
    crlf.write_bytes(body.replace(b"\n", b"\r\n"))
    assert load_golden(crlf).sha256 == load_golden(lf).sha256


def source(**fields: object) -> dict:
    return {**ANSWERABLE, "expected_sources": [{"file": "a.pdf", **fields}]}


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (source(evidence="x"), "exactly one of page or section"),
        (source(page=1, section="S", evidence="x"), "exactly one of page or section"),
        (source(page=1, evidence="  "), "evidence is empty"),
        (source(page=0, evidence="x"), "greater than 0"),
        ({**ANSWERABLE, "expected_sources": []}, "at least one expected source"),
        ({**ANSWERABLE, "unanswerable_type": "off_topic"}, "no rejection fields"),
        ({**ANSWERABLE, "category": "unanswerable"}, "category 'unanswerable'"),
        ({**UNANSWERABLE, "expected_sources": ANSWERABLE["expected_sources"]}, "no expected"),
        ({**UNANSWERABLE, "expected_rejection_stage": None}, "needs unanswerable_type"),
        ({**UNANSWERABLE, "category": "conceptual"}, "must have category"),
        ({**ANSWERABLE, "id": "Q-1"}, "should match pattern"),
        ({**ANSWERABLE, "category": "trivia"}, "Input should be"),
        ({**ANSWERABLE, "notes": "x"}, "Extra inputs"),
    ],
)
def test_each_rule_fails_with_a_clear_message(tmp_path: Path, row: dict, message: str) -> None:
    found = errors(tmp_path, row)
    assert any(message in e for e in found), found
    assert found[0].startswith("line 1 (")


def test_all_errors_are_listed_together(tmp_path: Path) -> None:
    found = errors(tmp_path, {**ANSWERABLE, "id": "bad"}, ANSWERABLE, ANSWERABLE)
    assert any(e.startswith("line 1 (bad)") for e in found)
    assert "duplicate ids: DI-001" in found


def test_invalid_json_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "golden.jsonl"
    path.write_text("{not json\n", encoding="utf-8")
    with pytest.raises(GoldenValidationError) as exc:
        load_golden(path)
    assert exc.value.errors[0].startswith("line 1: invalid JSON")


def test_the_real_golden_file_validates_without_corpus_files() -> None:
    golden = load_golden(REAL)  # read-only; needs no eval/sample_corpus files
    assert len(golden.items) > 0
    assert 0 < len(golden.answerable) <= len(golden.items)
