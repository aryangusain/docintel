"""Run an evaluation and save one run: retrieval ablations (no Gemini) or answers (Gemini).

Composition root like app/main.py: wires the real parser, retriever, LLM and DB into
app.evaluation. Stops at the first failing step. Validation, account and mapping errors save
nothing; a failure once retrieval has started saves a failed run without metrics; a rate-limit
abort saves nothing (rerun to resume from eval/.cache/).

    python -m scripts.run_eval retrieval --user-id <uuid> --corpus ../eval/sample_corpus \
        --environment local [--check-only]
    python -m scripts.run_eval answer --user-id <uuid> --corpus ../eval/sample_corpus \
        --environment local [--rpm 10] [--yes]
"""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess  # noqa: S404 - git only, fixed arguments
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.core.config import RetrievalConfig, Settings, get_settings
from app.core.documents import MIME_TYPES, DocumentRecord, NewChunk
from app.core.evaluation import CorpusDocument, NewEvalRun
from app.core.retrieval import RetrievalFilters, RetrievalResult, RetrievedChunk
from app.db.documents import PostgresDocumentRepository, create_pool
from app.db.eval_runs import PostgresEvalRepository
from app.embedding.fastembed import FastEmbedEmbedder
from app.embedding.reranker import RETRY_SECONDS, FastEmbedReranker
from app.evaluation.answer_eval import (
    AnswerSetup,
    Question,
    RateLimitAbort,
    plan_calls,
    run_answers,
)
from app.evaluation.cache import PLACEHOLDER_NONCE, Cache
from app.evaluation.golden import Golden, GoldenValidationError, load_golden
from app.evaluation.judge import JUDGE_MAX_OUTPUT_TOKENS, build_judge_prompt
from app.evaluation.mapping import (
    CorpusMismatchError,
    CorpusSection,
    CorpusText,
    map_evidence,
)
from app.evaluation.retrieval_eval import (
    ABLATIONS,
    K_VALUES,
    retrieve_checked,
    run_ablations,
    warm_up,
)
from app.evaluation.throttle import RateLimitTap, Throttle
from app.generation.answer import PIPELINE_VERSION, answer_events
from app.generation.gemini import GeminiLLM
from app.generation.prompt import build_prompt, render_sources
from app.ingestion.parse import parse_document
from app.ingestion.pdf import inspect_pdf
from app.ingestion.pipeline import index_document
from app.ingestion.validate import sha256_hex
from app.retrieval.hybrid import HybridRetriever

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CACHE = _REPO_ROOT / "eval/.cache"
_MIME_BY_SUFFIX = {f".{kind}": mime for kind, mime in MIME_TYPES.items()}
LOAD_PAUSE_SECONDS = RETRY_SECONDS + 5  # longer than the reranker's cooldown after a failed load
DEFAULT_RPM = 10
INDEXING_LABEL = "parse, chunk and embed only; excludes DB and Storage writes"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("retrieval", "retrieval ablations (no Gemini)"),
        ("answer", "answers and judge (Gemini; asks before calling)"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--user-id", type=UUID, required=True)
        p.add_argument("--corpus", type=Path, required=True)
        p.add_argument("--environment", choices=("local", "ec2"), required=True)
        p.add_argument("--golden", type=Path, default=_REPO_ROOT / "eval/golden_dataset.jsonl")
    sub.choices["retrieval"].add_argument(
        "--check-only", action="store_true", help="map evidence, save nothing"
    )
    sub.choices["answer"].add_argument("--rpm", type=float, default=DEFAULT_RPM)
    sub.choices["answer"].add_argument("--yes", action="store_true", help="skip the confirmation")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    settings = get_settings()
    return (
        run_retrieval(args, settings) if args.command == "retrieval" else run_answer(args, settings)
    )


class _Inputs:
    """Step 1 and 2 results: the golden file, the corpus files and the account's documents."""

    def __init__(self, golden: Golden, files: dict[str, Path]) -> None:
        self.golden = golden
        self.files = files
        self.data = {name: path.read_bytes() for name, path in files.items()}
        self.hashes = {name: sha256_hex(raw) for name, raw in self.data.items()}
        self.documents: dict[str, CorpusDocument] = {}  # by content hash

    def mime(self, name: str) -> str:
        return _MIME_BY_SUFFIX[self.files[name].suffix.lower()]


def _load_inputs(args: argparse.Namespace) -> _Inputs | None:
    """Step 1: the golden file (schema only), then the corpus files it names."""
    try:
        golden = load_golden(args.golden)
    except GoldenValidationError as exc:
        print("Golden file is invalid:", *exc.errors, sep="\n  ")
        return None
    print("Golden:", golden.sha256[:12], json.dumps(golden.counts()))
    files = {
        p.name: p for p in sorted(args.corpus.iterdir()) if p.suffix.lower() in _MIME_BY_SUFFIX
    }
    missing = sorted(golden.source_files() - files.keys())
    if missing:
        print("Golden source files missing from --corpus:", *missing, sep="\n  ")
        return None
    return _Inputs(golden, files)


def _check_account(repo: PostgresEvalRepository, user_id: UUID, inputs: _Inputs) -> bool:
    """Step 2: the account holds exactly the corpus, all ready, so no private documents leak."""
    documents = repo.corpus_documents(user_id)
    by_hash = {d.content_hash: d for d in documents if d.status == "ready"}
    hashes = inputs.hashes
    problems = [f"{d.filename}: {d.status}" for d in documents if d.status != "ready"]
    problems += [f"{n}: not indexed" for n, h in hashes.items() if h not in by_hash]
    problems += [
        f"{d.filename}: not in --corpus" for h, d in by_hash.items() if h not in hashes.values()
    ]
    if problems:
        print("The eval account must hold exactly the corpus, all ready:", *problems, sep="\n  ")
        return False
    inputs.documents = by_hash
    return True


def _models(
    settings: Settings, pool: Any
) -> tuple[FastEmbedEmbedder, FastEmbedReranker, HybridRetriever]:
    embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_batch_size)
    reranker = FastEmbedReranker(
        settings.reranker_model, settings.reranker_batch_size, settings.reranker_threads
    )
    retriever = HybridRetriever(embedder, PostgresDocumentRepository(pool, settings), reranker)
    return embedder, reranker, retriever


def _warm_models(embedder: FastEmbedEmbedder, reranker: FastEmbedReranker) -> None:
    """Load both models before the first timed question: loading is not latency."""
    embedder.embed_query("warm-up")
    warm_up(reranker.score, time.sleep, LOAD_PAUSE_SECONDS)


def _snapshot(settings: Settings, defaults: RetrievalConfig, inputs: _Inputs) -> dict[str, Any]:
    return {
        "defaults": defaults.model_dump(),
        "chunk_size_tokens": settings.chunk_size_tokens,
        "chunk_overlap_tokens": settings.chunk_overlap_tokens,
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model,
        "corpus": dict(sorted(inputs.hashes.items())),
        "git_dirty": _git_state()[1],
    }


def _answer_snapshot(settings: Settings, rpm: float) -> dict[str, Any]:
    """What an answer run adds to the saved config. Metadata only: never part of a cache key."""
    system, _ = build_prompt("", [], PLACEHOLDER_NONCE)
    judge_system, _ = build_judge_prompt("", "", "", "", [], PLACEHOLDER_NONCE)
    return {
        "gemini_model": settings.gemini_model,
        "judge_model": settings.gemini_model,  # the same GeminiLLM answers and judges
        "thinking_level": settings.gemini_thinking_level,
        "answer_max_output_tokens": settings.gemini_max_output_tokens,
        "judge_max_output_tokens": JUDGE_MAX_OUTPUT_TOKENS,
        "rpm": rpm,
        "pipeline_version": PIPELINE_VERSION,
        "prompt_hashes": {
            "answer_system": hashlib.sha256(system.encode()).hexdigest(),
            "judge_system": hashlib.sha256(judge_system.encode()).hexdigest(),
        },
    }


def _print_config(defaults: RetrievalConfig) -> None:
    print("Effective retrieval config (defaults):")
    print(json.dumps(defaults.model_dump(), indent=2))


def _failed(repo: PostgresEvalRepository, exc: Exception, base: dict, snapshot: dict) -> int:
    message = f"{type(exc).__name__}: {exc}"
    print(f"Run failed: {message}")
    _save(repo, NewEvalRun(status="failed", config=snapshot, error_message=message, **base))
    return 1


def run_retrieval(args: argparse.Namespace, settings: Settings) -> int:
    inputs = _load_inputs(args)
    if inputs is None:
        return 2
    golden = inputs.golden
    pool = create_pool(settings)
    try:
        repo = PostgresEvalRepository(pool, settings)
        if not _check_account(repo, args.user_id, inputs):
            return 2

        # 3. Re-parse with the app's parser and map evidence to spans.
        texts = []
        for name, raw in inputs.data.items():
            parsed = parse_document(raw, inputs.mime(name))
            sections = tuple(
                CorpusSection(s.page_number, s.heading, s.start, s.end) for s in parsed.sections
            )
            doc_id = inputs.documents[inputs.hashes[name]].id
            texts.append(CorpusText(doc_id, name, parsed.text, sections))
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
        _print_config(defaults)
        for name, flags in ABLATIONS.items():
            print(f"  {name:9} {flags}")
        answerable = len(golden.answerable)
        print(f"{len(ABLATIONS)} ablations x {answerable} answerable questions")
        if not repo.has_eval_columns():
            print("apply 003_eval_runs.sql first")
            return 2

        base = {
            "kind": "retrieval",
            "strategy": "ablations",
            "environment": args.environment,
            "question_count": answerable,
            "dataset_version": golden.sha256,
            "git_sha": _git_state()[0],
        }
        snapshot = _snapshot(settings, defaults, inputs)

        # 5. Retrieval starts: from here on a failure is saved as a failed run.
        embedder, reranker, retriever = _models(settings, pool)

        def retrieve(question: str, config: RetrievalConfig) -> RetrievalResult:
            return retriever.retrieve(args.user_id, question, config, RetrievalFilters())

        try:
            _warm_models(embedder, reranker)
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
            return _failed(repo, exc, base, snapshot)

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


def run_answer(args: argparse.Namespace, settings: Settings) -> int:
    inputs = _load_inputs(args)
    if inputs is None:
        return 2
    golden = inputs.golden
    pool = create_pool(settings)
    try:
        repo = PostgresEvalRepository(pool, settings)
        if not _check_account(repo, args.user_id, inputs):
            return 2
        defaults = settings.retrieval_defaults()
        _print_config(defaults)
        print(
            f"Model {settings.gemini_model}, thinking {settings.gemini_thinking_level}, "
            f"{args.rpm:g} rpm, {len(golden.items)} questions"
        )
        if not repo.has_eval_columns():
            print("apply 003_eval_runs.sql first")
            return 2

        base = {
            "kind": "answer",
            "strategy": "full",
            "environment": args.environment,
            "question_count": len(golden.items),
            "dataset_version": golden.sha256,
            "git_sha": _git_state()[0],
            "llm_model": settings.gemini_model,  # answers and judge: one model per run
        }
        snapshot = _snapshot(settings, defaults, inputs) | _answer_snapshot(settings, args.rpm)

        # Retrieval starts: once per question, with the defaults. Failures are saved as failed.
        embedder, reranker, retriever = _models(settings, pool)
        try:
            _warm_models(embedder, reranker)
            questions = []
            for item in golden.items:
                result, _ = retrieve_checked(
                    lambda q, c: retriever.retrieve(args.user_id, q, c, RetrievalFilters()),
                    item.question,
                    defaults,
                    time.sleep,
                    LOAD_PAUSE_SECONDS,
                )
                questions.append(Question(item, result))
            outcome = asyncio.run(_answer_phase(args, settings, defaults, questions))
        except RateLimitAbort as exc:
            print(f"Stopped: {exc}. Nothing saved; rerun to resume from eval/.cache/.")
            return 1
        except Exception as exc:  # any other failure after retrieval started is recorded
            return _failed(repo, exc, base, snapshot)
        if outcome is None:
            print("Not confirmed. Nothing saved.")
            return 0

        metrics = outcome.metrics | {"calls": dict(outcome.counters)}
        try:
            metrics["indexing"] = _indexing_throughput(inputs, embedder, settings)
        except Exception as exc:  # throughput is reported missing, the answers are kept
            metrics["indexing"] = {"error": type(exc).__name__}
        record = NewEvalRun(
            status="completed",
            config=snapshot,
            metrics=metrics,
            per_query=outcome.per_query,
            **base,
        )
        print(json.dumps({k: metrics[k] for k in ("refusals", "outcomes", "calls")}, indent=2))
        return 0 if _save(repo, record) else 1
    finally:
        pool.close()


async def _answer_phase(
    args: argparse.Namespace,
    settings: Settings,
    defaults: RetrievalConfig,
    questions: list[Question],
) -> Any:
    """Plan, confirm, answer and judge. None when the user does not confirm."""
    throttle = Throttle(args.rpm)
    llm = GeminiLLM(settings, pace=throttle.wait)
    tap = RateLimitTap(llm)
    threshold = defaults.abstain_score_threshold

    def events(question: str, chunks: list[RetrievedChunk], top: float | None) -> Any:
        return answer_events(question, chunks, tap, top_score=top, threshold=threshold)

    setup = AnswerSetup(
        events=events,
        judge=llm,
        tap=tap,
        throttle=throttle,
        cache=Cache(_CACHE / "llm"),
        answer_prompt=lambda q, c: build_prompt(q, c, PLACEHOLDER_NONCE),
        sources_text=lambda c: render_sources(c, PLACEHOLDER_NONCE),
        key_parts={
            "model": settings.gemini_model,
            "thinking_level": settings.gemini_thinking_level,
            "environment": args.environment,
            "pipeline_version": PIPELINE_VERSION,
        },
        answer_max_output_tokens=settings.gemini_max_output_tokens,
        threshold=threshold,
        llm_retries=settings.gemini_max_retries,
    )
    try:
        plan = plan_calls(questions, setup)
        print(
            f"Gemini calls planned: up to {plan.planned()} (answers {plan.answers}, judge "
            f"{plan.judges}), cache hits {plan.answer_hits + plan.judge_hits}, layer-1 refusals "
            f"{plan.layer1}, about {plan.planned() / args.rpm:.1f} min at {args.rpm:g} rpm, "
            f"model {settings.gemini_model}"
        )
        print(f"Maximum including retries: {plan.maximum(settings.gemini_max_retries)} calls")
        if not args.yes and input("Proceed? [y/N] ").strip().lower() != "y":
            return None
        return await run_answers(questions, setup)
    finally:
        await llm.aclose()


class _MemoryIndexing:
    """IndexingRepository that keeps nothing: throughput without DB writes."""

    def __init__(self, records: dict[UUID, DocumentRecord]) -> None:
        self._records = records
        self.chunks = 0
        self.failed: list[str] = []

    def claim_pending(self, document_id: UUID) -> DocumentRecord | None:
        return self._records.get(document_id)

    def save_chunks(self, document_id: UUID, title: str | None, chunks: list[NewChunk]) -> bool:
        self.chunks += len(chunks)
        return True

    def mark_failed(self, document_id: UUID, message: str) -> None:
        self.failed.append(message)

    def fail_interrupted(self, message: str) -> int:
        return 0


class _MemoryStorage:
    """FileStorage serving the corpus bytes: throughput without Storage reads or writes."""

    def __init__(self, data: dict[str, bytes]) -> None:
        self._data = data

    def download(self, path: str) -> bytes:
        return self._data[path]

    def upload(self, path: str, data: bytes, content_type: str) -> None:
        raise NotImplementedError

    def delete(self, path: str) -> None:
        raise NotImplementedError

    def signed_url(self, path: str, expires_in: int) -> str:
        raise NotImplementedError


def _indexing_throughput(
    inputs: _Inputs, embedder: FastEmbedEmbedder, settings: Settings
) -> dict[str, Any]:
    """The real index_document over the corpus, in memory (the embedder is already loaded)."""
    now = datetime.now(UTC)
    records = {}
    pages = 0
    for name, raw in inputs.data.items():
        mime = inputs.mime(name)
        page_count = inspect_pdf(raw)[0] if mime == MIME_TYPES["pdf"] else None
        pages += page_count or 0
        record = DocumentRecord(
            id=uuid4(),
            user_id=uuid4(),
            filename=name,
            mime_type=mime,
            size_bytes=len(raw),
            page_count=page_count,
            storage_path=name,
            content_hash=inputs.hashes[name],
            status="indexing",
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        records[record.id] = record
    repository = _MemoryIndexing(records)
    storage = _MemoryStorage(inputs.data)
    started = time.perf_counter()
    for document_id in records:
        index_document(
            document_id,
            repository=repository,  # type: ignore[arg-type]
            storage=storage,  # type: ignore[arg-type]
            embedder=embedder,
            settings=settings,
        )
    seconds = time.perf_counter() - started
    if repository.failed:
        return {"error": f"{len(repository.failed)} documents failed to index"}
    return {
        "docs": len(records),
        "pages": pages,  # PDF pages only
        "chunks": repository.chunks,
        "seconds": round(seconds, 3),
        "docs_per_s": len(records) / seconds,
        "pages_per_s": pages / seconds,
        "chunks_per_s": repository.chunks / seconds,
        "label": INDEXING_LABEL,
    }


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
