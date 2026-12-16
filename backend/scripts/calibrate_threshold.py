"""Measure top reranker logits to choose ``abstain_score_threshold``. Retrieval only, no Gemini.

Runs the real HybridRetriever with the env's default RetrievalConfig for one account, over
eval/calibration_questions.json (NOT golden) and then the golden questions, unchanged. The
threshold comes from the calibration set only; the golden counts are reported, never tuned on.

Rule: the 80th percentile of the off-topic logits, rounded down to a multiple of 0.5, and never
above the lowest answerable logit minus 1.0 (refusing an answerable question is the worse error).

    python -m scripts.calibrate_threshold --user-id <uuid>
"""

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from uuid import UUID

from app.core.config import get_settings
from app.core.retrieval import RetrievalFilters, RetrievalTrace
from app.db.documents import PostgresDocumentRepository, create_pool
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import FastEmbedReranker
from app.retrieval.hybrid import HybridRetriever

_REPO_ROOT = Path(__file__).resolve().parents[2]
GROUPS = ("answerable", "off_topic", "on_topic_unanswered")


def top_score(trace: RetrievalTrace) -> float | None:
    """The best reranker logit, or None when reranking was skipped, failed or had no input."""
    stage = next((s for s in trace.stages if s.stage == "rerank"), None)
    if stage is None or stage.status != "ok" or not stage.items:
        return None
    return stage.items[0].score


def stats(scores: list[float]) -> tuple[float, float, float]:
    return min(scores), statistics.median(scores), max(scores)


def overlap(a: list[float], b: list[float]) -> tuple[float, float] | None:
    """The shared part of the two score ranges, or None if they are apart."""
    lo, hi = max(min(a), min(b)), min(max(a), max(b))
    return (lo, hi) if lo <= hi else None


OFF_TOPIC_PERCENTILE = 80
ROUND_TO = 0.5
ANSWERABLE_MARGIN = 1.0


def percentile(values: list[float], pct: int) -> float:
    """Linear interpolation between closest ranks (statistics.quantiles, inclusive)."""
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[pct - 1]


def recommend(answerable: list[float], off_topic: list[float]) -> float:
    """The off-topic 80th percentile rounded down to 0.5, capped below every answerable score."""
    by_off_topic = math.floor(percentile(off_topic, OFF_TOPIC_PERCENTILE) / ROUND_TO) * ROUND_TO
    return min(by_off_topic, min(answerable) - ANSWERABLE_MARGIN)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--user-id", type=UUID, required=True)
    parser.add_argument(
        "--calibration", type=Path, default=_REPO_ROOT / "eval/calibration_questions.json"
    )
    parser.add_argument("--golden", type=Path, default=_REPO_ROOT / "eval/golden_dataset.jsonl")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

    settings = get_settings()
    config = settings.retrieval_defaults()
    pool = create_pool(settings)
    retriever = HybridRetriever(
        FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size),
        PostgresDocumentRepository(pool, settings),
        FastEmbedReranker(
            settings.reranker_model, settings.reranker_batch_size, settings.reranker_threads
        ),
    )

    def score(question: str) -> float | None:
        for _ in range(2):  # one retry if the reranker was busy or failed
            result = retriever.retrieve(args.user_id, question, config, RetrievalFilters())
            if (top := top_score(result.trace)) is not None or not result.chunks:
                return top
        return None

    try:
        with args.calibration.open(encoding="utf-8") as f:
            calibration = json.load(f)["questions"]
        with args.golden.open(encoding="utf-8") as f:
            golden = [json.loads(line) for line in f if line.strip()]

        print("Calibration questions (NOT golden): top reranker logit")
        by_group: dict[str, list[tuple[str, float]]] = {g: [] for g in GROUPS}
        for q in calibration:
            top = score(q["question"])
            print(f"  {q['id']:8} {q['group']:20} {_fmt(top)}  {q['question']}")
            if top is not None:
                by_group[q["group"]].append((q["id"], top))

        print("\nPer group: n, min, median, max")
        for group in GROUPS:
            values = [s for _, s in by_group[group]]
            print(
                f"  {group:20} n={len(values):2}  " + "  ".join(f"{v:7.2f}" for v in stats(values))
            )
        answerable = [s for _, s in by_group["answerable"]]
        for group in GROUPS[1:]:
            shared = overlap(answerable, [s for _, s in by_group[group]])
            print(
                f"  overlap answerable / {group}: "
                + ("none" if shared is None else f"{shared[0]:.2f} .. {shared[1]:.2f}")
            )
        lowest = sorted(by_group["answerable"], key=lambda p: p[1])[:3]
        print("  lowest answerable: " + ", ".join(f"{i} ({s:.2f})" for i, s in lowest))

        off_topic = [s for _, s in by_group["off_topic"]]
        threshold = recommend(answerable, off_topic)
        print(
            f"\nRecommended threshold: {threshold:.2f} (off-topic p{OFF_TOPIC_PERCENTILE} = "
            f"{percentile(off_topic, OFF_TOPIC_PERCENTILE):.2f}, rounded down to {ROUND_TO}; "
            f"cap = lowest answerable - {ANSWERABLE_MARGIN} = "
            f"{min(answerable) - ANSWERABLE_MARGIN:.2f})"
        )
        for group in GROUPS[1:]:
            values = [s for _, s in by_group[group]]
            refused = sum(s < threshold for s in values)
            print(f"  refuses {refused}/{len(values)} {group}")

        print("\nGolden questions, threshold applied without tuning:")
        wrong: list[str] = []
        caught: list[str] = []
        for row in golden:
            top = score(row["question"])
            refused = top is not None and top < threshold
            kind = row.get("expected_rejection_stage") or row["category"]
            print(f"  {row['id']} {kind:22} {_fmt(top)}  {'REFUSED' if refused else ''}")
            if row["answerable"] and refused:
                wrong.append(row["id"])
            if not row["answerable"] and refused:
                caught.append(row["id"])
        answerable_golden = sum(r["answerable"] for r in golden)
        print(f"  answerable wrongly refused: {len(wrong)}/{answerable_golden} {wrong}")
        print(f"  unanswerable refused by layer 1: {caught}")
    finally:
        pool.close()
    return 0


def _fmt(value: float | None) -> str:
    return "      -" if value is None else f"{value:7.2f}"


if __name__ == "__main__":
    sys.exit(main())
