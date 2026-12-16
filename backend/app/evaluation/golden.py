"""Load and validate eval/golden_dataset.jsonl. Read-only: the file is written by the human.

Schema only: no corpus files are needed (CI has none). The CLI checks that source files exist.
"""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Category = Literal["exact_match", "conceptual", "tables_numbers", "cross_document", "unanswerable"]


class GoldenValidationError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(f"{len(errors)} golden file error(s)")
        self.errors = errors


class ExpectedSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    page: int | None = Field(default=None, gt=0)
    section: str | None = Field(default=None, min_length=1)
    evidence: str

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.page is None) == (self.section is None):
            raise ValueError("exactly one of page or section is required")
        if not self.evidence.strip():
            raise ValueError("evidence is empty")
        return self


class GoldenItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^DI-\d{3}$")
    category: Category
    question: str = Field(min_length=1)
    expected_answer: str = Field(min_length=1)
    answerable: bool
    expected_sources: list[ExpectedSource]
    related_context: list[ExpectedSource] = []
    unanswerable_type: Literal["off_topic", "in_scope_missing_evidence"] | None = None
    expected_rejection_stage: Literal["retrieval_threshold", "generation_grounding"] | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        rejection = (self.unanswerable_type, self.expected_rejection_stage)
        if self.answerable:
            if not self.expected_sources:
                raise ValueError("an answerable row needs at least one expected source")
            if rejection != (None, None):
                raise ValueError("an answerable row has no rejection fields")
            if self.category == "unanswerable":
                raise ValueError("category 'unanswerable' on an answerable row")
        else:
            if self.expected_sources:
                raise ValueError("an unanswerable row has no expected sources")
            if None in rejection:
                raise ValueError(
                    "an unanswerable row needs unanswerable_type and expected_rejection_stage"
                )
            if self.category != "unanswerable":
                raise ValueError("an unanswerable row must have category 'unanswerable'")
        return self


@dataclass(frozen=True)
class Golden:
    items: tuple[GoldenItem, ...]
    sha256: str  # of the file bytes with CRLF as LF: the run's dataset_version

    @property
    def answerable(self) -> list[GoldenItem]:
        return [item for item in self.items if item.answerable]

    def counts(self) -> dict[str, object]:
        """Totals and per-category counts, always computed from the file."""
        return {
            "questions": len(self.items),
            "answerable": len(self.answerable),
            "unanswerable": len(self.items) - len(self.answerable),
            "by_category": dict(sorted(Counter(item.category for item in self.items).items())),
        }

    def source_files(self) -> set[str]:
        return {
            s.file for item in self.items for s in [*item.expected_sources, *item.related_context]
        }


def load_golden(path: Path) -> Golden:
    """Raises GoldenValidationError listing every problem, one line each."""
    data = path.read_bytes()
    errors: list[str] = []
    items: list[GoldenItem] = []
    for number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {number}: invalid JSON ({exc.msg})")
            continue
        try:
            items.append(GoldenItem.model_validate(raw))
        except ValidationError as exc:
            label = raw.get("id", "?") if isinstance(raw, dict) else "?"
            for err in exc.errors():
                where = ".".join(str(p) for p in err["loc"]) or "row"
                errors.append(f"line {number} ({label}) {where}: {err['msg']}")
    duplicates = sorted(i for i, n in Counter(item.id for item in items).items() if n > 1)
    if duplicates:
        errors.append(f"duplicate ids: {', '.join(duplicates)}")
    if not items and not errors:
        errors.append("no rows")
    if errors:
        raise GoldenValidationError(errors)
    # CRLF -> LF: a Windows checkout (core.autocrlf) and Linux must give the same dataset_version.
    return Golden(tuple(items), hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest())
