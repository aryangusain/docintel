"""Run the retrieval evaluation and save one run. Retrieval only, no Gemini.

Composition root like app/main.py: wires the real parser, retriever and DB into app.evaluation.
Stops at the first failing step. Validation, account and mapping errors save nothing; a failure
once retrieval has started saves a failed run without metrics.

    python -m scripts.run_eval retrieval --user-id <uuid> --corpus ../eval/sample_corpus \
        --environment local [--check-only]
"""

import argparse
import json
import os
import shutil
import subprocess  # noqa: S404 - git only, fixed arguments
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from app.core.config import RetrievalConfig, Settings, get_settings
from app.core.documents import MIME_TYPES
from app.core.evaluation import NewEvalRun
from app.core.retrieval import RetrievalFilters, RetrievalResult
from app.db.documents import PostgresDocumentRepository, create_pool
from app.db.eval_runs import PostgresEvalRepository
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import RETRY_SECONDS, FastEmbedReranker
from app.evaluation.golden import Golden, GoldenValidationError, load_golden
from app.evaluation.mapping import (
    CorpusMismatchError,
    CorpusSection,
    CorpusText,
    map_evidence,
)
from app.evaluation.retrieval_eval import ABLATIONS, K_VALUES, run_ablations, warm_up
from app.ingestion.parse import parse_document
from app.ingestion.validate import sha256_hex
from app.retrieval.hybrid import HybridRetriever

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CACHE = _REPO_ROOT / "eval/.cache"
_MIME_BY_SUFFIX = {f".{kind}": mime for kind, mime in MIME_TYPES.items()}
LOAD_PAUSE_SECONDS = RETRY_SECONDS + 5  # longer than the reranker's cooldown after a failed load


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    retrieval = sub.add_parser("retrieval", help="retrieval ablations (no Gemini)")
    retrieval.add_argument("--user-id", type=UUID, required=True)
    retrieval.add_argument("--corpus", type=Path, required=True)
    retrieval.add_argument("--environment", choices=("local", "ec2"), required=True)
    retrieval.add_argument("--golden", type=Path, default=_REPO_ROOT / "eval/golden_dataset.jsonl")
    retrieval.add_argument("--check-only", action="store_true", help="map evidence, save nothing")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    return run_retrieval(args, get_settings())


def run_retrieval(args: argparse.Namespace, settings: Settings) -> int:
    # 1. Golden file (schema only), then the corpus files it names.
    try:
        golden = load_golden(args.golden)
    except GoldenValidationError as exc:
        print("Golden file is invalid:", *exc.errors, sep="\n  ")
        return 2
    print("Golden:", golden.sha256[:12], json.dumps(golden.counts()))
    files = {
        p.name: p for p in sorted(args.corpus.iterdir()) if p.suffix.lower() in _MIME_BY_SUFFIX
    }
    missing = sorted(golden.source_files() - files.keys())
    if missing:
        print("Golden source files missing from --corpus:", *missing, sep="\n  ")
        return 2
    data = {name: path.read_bytes() for name, path in files.items()}
    hashes = {name: sha256_hex(raw) for name, raw in data.items()}

    pool = create_pool(settings)
    try:
        repo = PostgresEvalRepository(pool, settings)
        # 2. The account must hold exactly the corpus, all ready: no private documents in runs.
        documents = repo.corpus_documents(args.user_id)
        by_hash = {d.content_hash: d for d in documents if d.status == "ready"}
        problems = [f"{d.filename}: {d.status}" for d in documents if d.status != "ready"]
        problems += [f"{n}: not indexed" for n, h in hashes.items() if h not in by_hash]
        problems += [
            f"{d.filename}: not in --corpus" for h, d in by_hash.items() if h not in hashes.values()
        ]
        if problems:
            print(
                "The eval account must hold exactly the corpus, all ready:", *problems, sep="\n  "
            )
            return 2

        # 3. Re-parse with the app's parser and map evidence to spans.
        texts = []
        for name, raw in data.items():
            parsed = parse_document(raw, _MIME_BY_SUFFIX[files[name].suffix.lower()])
            sections = tuple(
                CorpusSection(s.page_number, s.heading, s.start, s.end) for s in parsed.sections
            )
            texts.append(CorpusText(by_hash[hashes[name]].id, name, parsed.text, sections))
        chunks = repo.corpus_chunks(args.user_id)
        try:
            mapping = map_evidence(golden.items, texts, chunks)
        except CorpusMismatchError as exc:
            print(f"Corpus mismatch: {exc}")
            return 2
        if mapping.unmapped:
            print("Unmapped evidence:")
            for u in mapping.unmapped:
                kind = " (related_context)" if u.related else ""
                print(f"  {u.item_id} {u.file} @ {u.where!r}{kind}: {u.reason}")
            return 2
        _print_mapping(golden, mapping.spans)
        if args.check_only:
            return 0

        # 4. What will run.
        defaults = settings.retrieval_defaults()
        print("Effective retrieval config (defaults):")
        print(json.dumps(defaults.model_dump(), indent=2))
        for name, flags in ABLATIONS.items():
            print(f"  {name:9} {flags}")
        answerable = len(golden.answerable)
        print(f"{len(ABLATIONS)} ablations x {answerable} answerable questions")

        if not repo.has_eval_columns():
            print("apply 003_eval_runs.sql first")
            return 2

        git_sha, git_dirty = _git_state()
        base = {
            "kind": "retrieval",
            "strategy": "ablations",
            "environment": args.environment,
            "question_count": answerable,
            "dataset_version": golden.sha256,
            "git_sha": git_sha,
        }
        snapshot = {
            "defaults": defaults.model_dump(),
            "chunk_size_tokens": settings.chunk_size_tokens,
            "chunk_overlap_tokens": settings.chunk_overlap_tokens,
            "embedding_model": settings.embedding_model,
            "reranker_model": settings.reranker_model,
            "corpus": dict(sorted(hashes.items())),
            "git_dirty": git_dirty,
        }

        # 5. Retrieval starts: from here on a failure is saved as a failed run.
        reranker = FastEmbedReranker(
            settings.reranker_model, settings.reranker_batch_size, settings.reranker_threads
        )
        retriever = HybridRetriever(
            FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size),
            PostgresDocumentRepository(pool, settings),
            reranker,
        )

        def retrieve(question: str, config: RetrievalConfig) -> RetrievalResult:
            return retriever.retrieve(args.user_id, question, config, RetrievalFilters())

        try:
            warm_up(reranker.score, time.sleep, LOAD_PAUSE_SECONDS)
            run = run_ablations(
                retrieve,
                golden.items,
                mapping.spans,
                defaults,
                {c.chunk_id: c.chunk_index for c in chunks},
                sleep=time.sleep,
                load_pause=LOAD_PAUSE_SECONDS,
            )
        except Exception as exc:  # any failure after retrieval started is recorded
            print(f"Run failed: {type(exc).__name__}: {exc}")
            _save(
                repo,
                NewEvalRun(
                    status="failed",
                    config=snapshot,
                    error_message=f"{type(exc).__name__}: {exc}",
                    **base,
                ),
            )
            return 1

        snapshot["ablations"] = {name: c.model_dump() for name, c in run.configs.items()}
        record = NewEvalRun(
            status="completed",
            config=snapshot,
            metrics={name: m.model_dump(mode="json") for name, m in run.metrics.items()},
            per_query=[q.model_dump(mode="json") for q in run.per_query],
            **base,
        )
        _print_metrics(run.metrics)
        return 0 if _save(repo, record) else 1
    finally:
        pool.close()


def _save(repo: PostgresEvalRepository, record: NewEvalRun) -> bool:
    """Save the run; if that fails, keep it as JSON under eval/.cache/ so nothing is lost."""
    try:
        run_id = repo.save_run(record)
    except Exception as exc:  # the DB failing must not lose a finished run
        _CACHE.mkdir(parents=True, exist_ok=True)
        path = _CACHE / f"run-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{record.status}.json"
        path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
        print(f"Save failed ({type(exc).__name__}); the run is in {path}")
        return False
    print(f"Saved {record.status} run {run_id}")
    return True


def _git_state() -> tuple[str | None, bool | None]:
    """(HEAD sha, uncommitted changes), or the GIT_SHA env var and None without git."""
    git = shutil.which("git")
    if git is None:
        return os.environ.get("GIT_SHA"), None
    try:
        sha = subprocess.run(  # noqa: S603 - fixed arguments
            [git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
        dirty = subprocess.run(  # noqa: S603 - fixed arguments
            [git, "status", "--porcelain"], capture_output=True, text=True, check=True, timeout=10
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return os.environ.get("GIT_SHA"), None
    return sha, bool(dirty)


def _print_mapping(golden: Golden, spans: dict) -> None:
    print("Evidence mapping (item: sources, spans, split spans):")
    for item in golden.answerable:
        found = spans[item.id]
        split = sum(s.split for alternatives in found for s in alternatives)
        total = sum(len(alternatives) for alternatives in found)
        print(f"  {item.id}: {len(found)} sources, {total} spans, {split} split")


def _print_metrics(metrics: dict) -> None:
    keys = [f"recall_at_{k}" for k in K_VALUES] + [f"precision_at_{k}" for k in K_VALUES] + ["mrr"]
    print(f"\n{'ablation':10}" + "".join(f"{k.replace('_at_', '@'):>12}" for k in keys))
    for name, m in metrics.items():
        row = m.overall.model_dump()
        print(f"{name:10}" + "".join(f"{row[k]:12.3f}" for k in keys))


if __name__ == "__main__":
    sys.exit(main())
