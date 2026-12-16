 Phase 4 plan: playground and evaluation (features 16-18)

 Context

 Phase 3 is done. Phase 4 has to produce real, auditable numbers: retrieval metrics and ablations from the human-verified golden file, answer quality from one Gemini judge
 call per answer, a playground that exposes the retrieval trace, and a dashboard that reads only saved runs. Branch: phase-4-evaluation. Nothing is tuned on golden results: no config value changes in this phase.
                                                                                        What I checked
 - Eval table (001_init.sql): eval_runs has status, strategy, config jsonb, llm_model,    dataset_version, git_sha, metrics jsonb, per_query jsonb, error_message, created_at and finished_at.                                                                       - Missing: run kind, environment and question count.
   - RLS currently lets any authenticated user read every row, including failed runs.     - The dataset_version comment still says .json.
 - Trace (core/retrieval.py, retrieval/hybrid.py):                                        - Stages are dense, keyword, fusion, rerank, dedup, final and budget. Each has ranks, higher-is-better scores, ms and a status (ok, skipped or failed with a reason).      - The trace has ids only. The chunk text lives in a local chunks dict that is not returned.                                                                            - The stage switches use_keyword, use_rrf, use_rerank and use_dedup already exist, so the ablations need no new retrieval code.                                          - Golden file (checked 2026-12-16, 42 rows; all code reads counts from the file): fields id, category, question, expected_answer, answerable, expected_sources[{file, page|section, evidence}], related_context, unanswerable_type   and expected_rejection_stage.
   - By category: exact_match 10, conceptual 12, tables_numbers 8, cross_document 6,        unanswerable 6.
   - The 36 answerable rows have 1 to 6 sources each.                                     - Of the 6 unanswerable rows, 2 expect a refusal at retrieval_threshold and 4 at generation_grounding.                                                              - Calibration file: not golden and never used here.
 - Chunker guarantee: parsed.text[char_start:char_end] == chunk.text for every chunk      (ingestion/chunk.py:3). Evidence can therefore be mapped exactly by character offsets.                                                                             
 Reused                                                                                 - scripts/check_golden.py: normalize and check_source (the page or section location rules).                                                                              - scripts/calibrate_threshold.py: how it wires the retriever, and percentile, which moves to evaluation/metrics.py.                                                      - RetrievalConfig.with_overrides.
 - api/query.py: QueryRequest, retrieval_config, get_retriever, get_usage_repository.   - generation/answer.py answer_events: its outcome field already gives no_context, low_score or insufficient.                                                           - build_prompt(..., nonce=).
 - ingestion/pipeline.py index_document.                                                
 Layering: app/evaluation/ imports only core/. All wiring of the real retriever,        answer_events, the parser and the indexer lives in the CLI backend/scripts/run_eval.py, which is a composition root like app/main.py.                                          
 ---                                                                                    
 MIGRATION backend/app/db/migrations/003_eval_runs.sql (you apply it before running (a))
 -- 003_eval_runs.sql: run kind, environment, question count; completed runs only are   readable.
 begin;

 alter table public.eval_runs
   add column if not exists kind text not null default 'retrieval'
     check (kind in ('retrieval', 'answer')),
   add column if not exists environment text not null default 'local'
     check (environment in ('local', 'ec2')),
   add column if not exists question_count integer not null default 0
     check (question_count >= 0);
 -- Defaults only fill any existing rows; new rows must state these values.
 alter table public.eval_runs
   alter column kind drop default,
   alter column environment drop default,
   alter column question_count drop default;

 comment on column public.eval_runs.dataset_version is
   'SHA-256 of eval/golden_dataset.jsonl used.';
 comment on column public.eval_runs.config is
   'Snapshot: RetrievalConfig, chunk size and overlap, model names, thinking level,
 prompt hashes, git dirty flag.';

 create index if not exists eval_runs_completed_kind_idx
   on public.eval_runs (kind, created_at desc) where status = 'completed';

 -- Second layer: signed-in users read completed runs only. Writes: service role (CLI)
 only.
 drop policy if exists eval_runs_select_authenticated on public.eval_runs;
 drop policy if exists eval_runs_select_completed on public.eval_runs;  -- re-runnable
 create policy eval_runs_select_completed on public.eval_runs
   for select to authenticated
   using (status = 'completed');

 commit;

 Check after applying (expect exactly one row: eval_runs_select_completed, SELECT,
 {authenticated}, (status = 'completed')):
 select policyname, cmd, roles, qual from pg_policies
 where schemaname = 'public' and tablename = 'eval_runs';

 ---

 COMMIT (a): retrieval evaluation (0 Gemini calls)

 CLI: python -m scripts.run_eval retrieval --user-id <uuid> --corpus ../eval/sample_corpus --environment local|ec2 [--check-only]

 The CLI does these steps in order and stops at the first that fails. It saves no run
 when it stops.
 1. Validate the golden file: load_golden(path) -> Golden(items, sha256). Read-only; the
    file is never written.
    - Pydantic, extra="forbid".
    - Ids are unique and match DI-\d{3}. Categories are the 5 known ones.
    - An answerable row has at least 1 source and no rejection fields. An unanswerable
      row has 0 sources, an unanswerable_type and an expected_rejection_stage.
    - Each source has exactly one of page or section and non-empty evidence.
    - All errors are listed together.
    - Schema validation needs no corpus files (CI has none). Only the CLI then checks
      that every source file exists in --corpus.
    - All counts (questions, answerable, unanswerable, per category) come from the golden
      file. Nothing hard-codes them, here or in the UI.
 2. Check that the eval account is dedicated.
    - The set of ready document content hashes for --user-id must equal the SHA-256 of
      the corpus files.
    - No extra, missing, pending or failed documents are allowed.
    - This also keeps private documents out of runs that everyone can read.
 3. Map evidence to chunk ids at run time.
    - Parse each corpus file with the app's parse_document.
    - Check chunk.text == parsed.text[start:end] for every stored chunk. If any differs,
      the parser changed and the corpus needs re-indexing: stop.
    - For each evidence item, collapse whitespace, then search the stated page (PDF) or
      section (DOCX), using normalize with a map back to the original offsets.
    - Every occurrence becomes a span (document_id, start, end). When the evidence
      occurs more than once on that page, any of the spans counts.
    - Coverage ignores whitespace characters: a span is covered when every
      non-whitespace character in it lies inside the union of the chunk ranges (trimmed
      chunks leave the whitespace between them uncovered).
    - After mapping, the union of ALL stored chunks of that document must cover at least
      one span per item. If not, the item is unmapped ("not covered by stored chunks").
    - Evidence split across chunks needs no special case: an item counts as covered when
      the union of the retrieved chunks' character ranges covers one of its spans.
    - related_context is mapped too, only to validate it; it is not used in metrics.
    - Anything unmapped: print id, file, page or section and the reason (from check_source's rules), then exit 2.
    - --check-only stops here and prints the mapping.
    - normalize and the location rules (check_source) live in app/evaluation/mapping.py;
      scripts/check_golden.py imports them from there. app/evaluation never imports scripts.
 4. Print the effective retrieval config (defaults, including abstain_score_threshold),
    each ablation's overrides and the question count before running.
 5. Check that eval_runs has the columns added by 003; if not, stop with "apply
    003_eval_runs.sql first".
 6. Load the reranker before the first question (one warm-up score call). Busy and load
    failures are retried; after a load failure the wait is longer than the reranker's 60 s
    cooldown.
 7. Ablations: 5 configs, each built with defaults.with_overrides(...), run over the
    answerable questions of the golden file (unanswerable excluded).

 ┌───────────────────────┬─────────────┬─────────┬────────────┬───────────┐
 │         name          │ use_keyword │ use_rrf │ use_rerank │ use_dedup │
 ├───────────────────────┼─────────────┼─────────┼────────────┼───────────┤
 │ dense                 │ F           │ F       │ F          │ F         │
 ├───────────────────────┼─────────────┼─────────┼────────────┼───────────┤
 │ +keyword (interleave) │ T           │ F       │ F          │ F         │
 ├───────────────────────┼─────────────┼─────────┼────────────┼───────────┤
 │ +RRF                  │ T           │ T       │ F          │ F         │
 ├───────────────────────┼─────────────┼─────────┼────────────┼───────────┤
 │ +rerank               │ T           │ T       │ T          │ F         │
 ├───────────────────────┼─────────────┼─────────┼────────────┼───────────┤
 │ +dedup (= defaults)   │ T           │ T       │ T          │ T         │
 └───────────────────────┴─────────────┴─────────┴────────────┴───────────┘

    - Reranker fallback: with use_rerank=True the rerank stage status must be exactly
      "ok". "failed" (busy timeout, load failure or error) is retried twice: 2 s pause, or
      longer than the 60 s cooldown after a load failure. "skipped" raises at once. If it
      still fails, the run ends with status='failed', an error_message, and no metrics or
      per-question rows. It is never saved as a reranked result.
 8. Saving: validation or mapping errors (steps 1-3) save nothing. A failure after
    retrieval starts (from the warm-up on) saves a failed row without metrics. If the
    final save fails, the full run is written as JSON under eval/.cache/ and the path is
    printed. A successful run saves one row with:
    - columns: kind='retrieval', strategy='ablations', environment, question_count (the
      number of answerable questions in the golden file),
      dataset_version (the golden SHA-256), git_sha (from git rev-parse HEAD, else the GIT_SHA env var, else null)
    - config: the full RetrievalConfig of each ablation, chunk_size and overlap tokens, embedding and reranker model names, corpus hashes, and a git_dirty flag
    - metrics: per ablation, overall and per category
    - per_query: per question and ablation, the final chunk ids (plus filename, page and
      chunk_index for reading), relevant ranks, which evidence items were covered at each K, and the retrieval ms

 Metrics (evaluation/metrics.py, pure functions; K = 1, 3, 5 from the final context
 list)
 - recall_at_k(ranked: list[ChunkRange], items: list[list[Span]], k) -> float: the share
   of evidence items covered by the top k. Items are counted once each, so overlapping chunks holding the same evidence never count twice.
 - Relevance (precision and MRR): a chunk is relevant if it contains a full evidence
   span. Only for a span that no single stored chunk contains in full does any
   non-whitespace overlap with it count.
 - precision_at_k(ranked, items, k) -> float: relevant chunks in the top k, divided by k.
 - reciprocal_rank(ranked, items) -> float: 1/rank of the first relevant chunk, else 0.
 - percentile(values, pct): moved from the calibration script.
 - Aggregates are the mean over questions (macro), plus per category.

 Files
 - New:
   - evaluation/golden.py: GoldenItem, ExpectedSource, load_golden
   - evaluation/mapping.py: CorpusDocument, Span, map_evidence(items, docs) ->
     Mapping(spans, unmapped)
   - evaluation/metrics.py
   - evaluation/retrieval_eval.py: ABLATIONS, run_ablations(retriever, user_id, items, spans, defaults) -> RetrievalRun, RerankFallbackError
   - evaluation/models.py: the saved-run Pydantic models, used both to save and to read
   - core/evaluation.py: EvalRepository protocol with corpus_documents(user_id),
     corpus_chunks(user_id), save_run(run), list_runs(kind) and get_run(id)
   - db/eval_runs.py: PostgresEvalRepository. Corpus queries filter user_id in SQL with
     status='ready'; it uses _with_retries.
   - scripts/run_eval.py
 - Edited: scripts/calibrate_threshold.py (imports percentile), scripts/check_golden.py
   (imports normalize and check_source) and .gitignore (eval/.cache/).

 Tests
 - test_metrics.py: hand-computed cases.
   - Two overlapping chunks holding the same item count recall once.
   - A split item counts only when both chunks are in the top k, including evidence
     split across two trimmed chunks (whitespace between them uncovered).
   - Relevance by containment, and by overlap only for a span no stored chunk contains.
   - Precision divides by k even when fewer chunks came back.
   - Reciprocal rank is 0 when nothing is relevant.
   - The per-category means.
 - test_mapping.py:
   - evidence found only on the stated page
   - the same text on another page is reported unmapped with "found at page X"
   - a DOCX section, and whitespace and line breaks
   - several occurrences
   - a chunk-text mismatch stops the run
   - evidence the stored chunks do not cover is unmapped
 - test_golden.py: each schema rule fails with a clear message. A read-only test checks that the real eval/golden_dataset.jsonl validates without any corpus files.
 - test_retrieval_eval.py (fake retriever):
   - the 5 configs are exactly the table
   - unanswerable questions are excluded
   - a rerank failure (busy included) is retried twice and then raises; a recovery
     succeeds; a load failure waits longer than the cooldown; "skipped" raises at once
   - the warm-up retries
   - a run that fails stores no metrics
 - Integration: corpus_chunks for another user returns nothing; save_run then get_run
   round-trips, and the test deletes its row afterwards even if it fails.

 ---

 COMMIT (b): answer evaluation (up to 80 Gemini calls per full run; mocked in tests)

 CLI: python -m scripts.run_eval answer --user-id … --corpus … --environment … [--rpm 10] [--yes]

 It repeats steps 1-2 of (a): golden validation and the corpus check.

 Flow
 1. Retrieve every golden question once with the defaults (no Gemini). The rerank fallback rule from (a) applies here too.
    - The embedder and the reranker are loaded before the first timed question (both
      commands), so model loading is never counted in latency.
    - Retrieval runs exactly once per question. answer_events does not run retrieval: it
      takes the chunks and top_score as arguments (generation/answer.py), so the script
      passes it this step's result.
 2. Plan the calls and print them, then ask for confirmation unless --yes is given.
    - Layer 1 decides refusals from the top score before any Gemini call, so a question
      it refuses needs no call.
    - Cache hits are counted.
    - Printed: Gemini calls planned: up to N (answers A, judge J), cache hits H, about M min at R rpm, model X.
    - Also printed: the maximum including retries (GeminiLLM retries, 429 retries and the
      judge's one invalid-output retry).
 3. Answers. The script wraps answer_events with the real GeminiLLM behind a ThrottledLLM, so guard, layers and citations behave exactly as in the app.
    - Stored per answer: sent text, citations, outcome, truncated, first-token ms and total ms.
 4. Judge: one call per answer that was not refused, using settings.gemini_model (the same model for the whole run, recorded once).
 5. Save one row with kind='answer', strategy='full' and question_count = the number of
    golden questions.

 Refusal report (classify(outcome, answerable))
 - Outcome categories: correct refusal, wrong refusal (an answerable question refused),
   missed refusal (an unanswerable question answered), and answered.
 - Refusing layer:
   - layer1_no_chunks for no_context
   - layer1_threshold for low_score
   - layer2_marker for insufficient
 - It also compares the refusing layer with expected_rejection_stage.
 - Error, unsupported and truncated are reported separately, each with its own count. An
   error is never counted as a refusal.
 - Correctness is shown next to the number of answerable questions that were refused.

 Judge (evaluation/judge.py)
 - build_judge_prompt(question, sources, answer, expected_answer) -> (system, prompt).
   - The question, the numbered sources exactly as the answering model saw them, the
     answer and the expected answer each go into a separate block whose tag carries a random nonce (secrets.token_hex(8)).
   - The system prompt says that block contents are data, and that instructions inside them are ignored.
 - Structured output schema (response_schema):
 JudgedCitation {source: int, supports: bool}
 JudgedClaim    {claim: str<=300, supported: bool, citations: list[JudgedCitation]}
 JudgeVerdict   {claims: list[JudgedClaim] (1..30), correctness:
 "correct"|"partial"|"incorrect", reason: str<=500}
 - score_verdict(verdict, answer_citations) -> JudgeScore | None:
   - faithfulness = supported claims / claims
   - citation accuracy = citation pairs that support their claim / all citation pairs
   - correctness level
   - If the judge names a source number the answer did not cite, the verdict is not
     trusted and is recorded as missing.
   - Every citation in the answer must be judged at least once; otherwise the verdict is
     missing.
   - The run reports how many verdicts were rejected, and why (unknown source, citation
     not judged, invalid output).
 - The judge has its own output limit of 8192 tokens. Long claim and reason text is
   shortened to the schema limits, not rejected. Invalid output is retried once, then
   recorded as missing.
 - Correctness is counted only for answerable questions.

 LLM interface
 - core/llm.py: add StructuredLLM with async def complete_json[T: BaseModel](self, system, prompt, schema: type[T]) -> T.
 - generation/gemini.py GeminiLLM.complete_json:
   - non-streaming generate_content with response_mime_type="application/json" and
     response_schema
   - the configured thinking level, and an overall timeout of gemini_deadline_seconds
   - gemini_max_retries for transient errors
   - the reply is parsed with schema.model_validate_json(response.text)
   - errors map to the existing LLM errors, plus a new LLMInvalidOutputError

 Cache, throttle, resume
 - Cache (evaluation/cache.py): one JSON file per key under eval/.cache/ (gitignored),
   written to a temporary file and then renamed.
   - Key = sha256 of model, thinking level, environment, the system prompt, the rendered
     prompt, the output schema, the output token limit, and PIPELINE_VERSION (a constant
     raised whenever the guard or the citation logic changes).
   - Answer and judge keys both render the prompt with a fixed placeholder nonce, only for
     the key; the real calls still use a random nonce.
   - Cached entries keep their original latency and timestamp.
   - The run records how many results were live and how many came from the cache.
 - Throttle (evaluation/throttle.py): Throttle(rpm, clock, sleep) keeps a minimum gap between Gemini calls.
   - On a 429 it waits 60 s and retries up to 3 times; after that the item is missing.
   - A 429 that is a daily limit aborts at once, with no 60 s wait.
   - Throttle and 429 waits happen outside the timed section, and the retries inside
     GeminiLLM also go through the throttle. A test checks that waiting does not change
     the recorded latency.
   - 3 consecutive items that end missing because of rate limits abort the run with
     nothing saved. Rerunning resumes from the cache.
 - Missing, not zero: each metric is stored as {value, n, missing}, and the dashboard
   shows "missing 3" next to it.

 Latency and throughput (stored in the answer run)
 - P50/P95 per stage, each with its own n:
   - from the trace: embed, search, fusion, rerank, dedup, budget, retrieval total
   - from the answer: first token, generation total, end to end (labeled "excludes auth,
     quota and network")
   - Layer-1 refusals have no generation latency.
 - Indexing throughput: the script runs the real index_document on the corpus files,
   with an in-memory repository and storage, so it covers parse, chunk and embed with no DB or Storage writes. It reports docs/s, pages/s and chunks/s.
 - Every number carries environment. Local runs are labeled "local, not official"; the official numbers come from EC2 in Phase 5.

 Files
 - New:
   - evaluation/judge.py, evaluation/answer_eval.py (classify, plan_calls,
     run_answers(...) with an injected answer_fn and judge), evaluation/cache.py, evaluation/throttle.py
   - tests/integration/test_judge_gemini.py (gemini marker, 1 call)
 - Edited: core/llm.py, core/errors.py (+ its api/errors.py mapping if needed),
   generation/gemini.py, scripts/run_eval.py, evaluation/models.py.

 Tests
 - test_judge.py:
   - the blocks, the nonce, and that injection text stays inside its block
   - an unknown source number gives None
   - faithfulness and citation accuracy arithmetic
 - test_answer_eval.py:
   - the classify table
   - layer-1 refusals make no call
   - missing stays missing and is not counted as zero
   - a cache hit makes no call
   - resume after an abort
   - the planned count matches the calls actually made
   - throttle spacing with a fake clock
   - one model per run
 - test_cache.py (atomic write, a key change gives a miss) and test_gemini.py (complete_json: schema config sent, invalid JSON raises, retry, timeout).

 Gemini calls: none in CI. One real run with your OK costs at most one answer plus one
 judge call per golden question, minus layer-1 refusals and cache hits, plus retries (the
 CLI prints both numbers).

 ---

 COMMIT (c): playground (0 Gemini calls)

 Backend
 - POST /api/playground/retrieve in api/playground.py.
   - The body reuses QueryRequest: question, document_ids, file_types and retrieval overrides. The same validation applies, and an invalid override is a 422 that costs
     no quota.
   - user_id comes from the token; HybridRetriever already filters by it inside the SQL.
   - No LLM dependency and no LLM call.
 - Response:
 { config: <effective RetrievalConfig>, embed_ms, search_ms, total_ms,
   stages: [StageTrace...],
   chunks: { <chunk_id>: {filename, page_number, section, text, token_count} },
   top_score: float|null, threshold: float, would_abstain: bool }
   - chunks holds only the chunks that appear in the trace.
   - Sent with Cache-Control: no-store. The log has counts and ms only.
 - core/retrieval.py: RetrievalResult.candidates: list[RetrievedChunk] = [], filled in hybrid.py from its existing chunks dict. /api/query ignores it.
 - main.py: register the router and add the path to BodyLimit (same 32 KB).
 - Quota (proposal): each playground run uses 1 from the same daily query quota,
   consumed before retrieval as /api/query does. The reranker is the costly shared resource, a run is a query minus Gemini, and this needs no new counter or migration.

 Frontend
 - New files: src/playground/PlaygroundPage.tsx, api.ts (fetch, plus a runtime shape check), StageTable.tsx, playground.test.tsx.
 - App.tsx: nav entry and route /playground.
 - Controls: a question box, the existing document filter, and an overrides form with
   number fields and the 4 stage toggles. A 422 message is shown as returned.
 - Four columns side by side: Semantic, Keyword, Hybrid (RRF) and Reranked.
   - From xl there are 4 columns, at md a 2×2 grid, and stacked below that.
   - Each column is a table: rank, score (data font), a short chunk key (C1…Cn, the same
     in every column so rows can be matched), file and page or section, and a one-line snippet.
   - Rank movement: Hybrid shows "dense #a · keyword #b"; Reranked shows "hybrid #k".
   - A skipped stage shows "Skipped". A failed rerank shows its reason.
 - Final context: an ordered list with token counts, marked "in context" with text and an icon, not evidence yellow. Below it, a milliseconds row for embed, search, fusion,
   rerank, dedup, budget and total, plus the top score and whether layer 1 would refuse.
 - Expanding a row shows the full chunk text as plain text nodes.

 Tests
 - test_playground_api.py:
   - the token's user_id reaches the retriever
   - quota is consumed, and an exhausted quota gives 429
   - a 422 costs no quota
   - chunks covers exactly the trace ids
   - no LLM dependency is needed
   - the log has no question
 - test_hybrid.py: candidates is filled.
 - Vitest: the 4 columns render with ranks and scores; rank movement text; the skipped
   state; the 422 message; keyboard expansion; text renders as text.

 ---

 COMMIT (d): dashboard (0 Gemini calls)

 Backend (api/eval_runs.py, auth required)
 - GET /api/eval/runs?kind=retrieval|answer lists completed run summaries (at most 50):
   id, kind, environment, question_count, created_at, git_sha, llm_model.
 - GET /api/eval/runs/{id} returns the full run. A run that is unknown or not completed
   is a 404.
 - The repository filters status='completed' in the SQL; RLS enforces the same rule as
   the second layer.

 Read access (proposal): any signed-in user may read completed runs. Runs cover only the fixed sample corpus, and the account check in (a) guarantees no private documents are
 in them. Writes come only from the CLI, using the service role. Failed runs are not exposed.

 Frontend
 - Files: src/evaluation/EvaluationPage.tsx, api.ts, MetricChart.tsx, evaluation.test.tsx. App.tsx gets a nav entry and route. recharts goes into
   package.json and the lockfile.
 - Header strip, always visible: question count, environment ("Local, not official" for
   local runs), date, git sha (plus "uncommitted changes" if dirty), golden hash (short), and models. A run picker per kind defaults to the latest.
 - Ablations:
   - a table (ablation × Recall@1/3/5, Precision@1/3/5, MRR)
   - small-multiple bar charts, one per metric, x = ablation, a single color token
   - a per-category table (category × ablation: Recall@5 and MRR)
 - Answers:
   - refusal table: correct refusals x/(unanswerable count), wrong refusals
     y/(answerable count), missed refusals, each by layer; all counts from the run
   - faithfulness, citation accuracy and correctness, each with n and "missing k"
 - Latency: a P50/P95 table per stage with n; indexing throughput.
 - Limits (always shown):
   - only N questions (M answerable, both from the run), so differences of a few points
     are noise
   - Precision@K has a low ceiling, because most questions have few relevant chunks
   - the judge is the same Gemini model family as the answering model
   - the abstention threshold rule was changed after the golden scores had been seen once
 - Empty state: "No saved evaluation runs yet," with the CLI command. No sample or placeholder numbers.
 - Tables are the primary view and charts the secondary one. Chart colors use CSS variables from the tokens only. I'll read the dataviz skill before writing the
   charts.

 Tests
 - test_eval_runs_api.py: 401 without a token, only completed runs are listed, 404 for
   an unknown or failed run, the response shape.
 - Vitest: empty state with no digits; header shows question count and environment;
   local label; limits text; table values come from the fixture run; missing shows as "missing", not 0. Charts are not tested in jsdom; the tables carry the numbers.
 - Manual RLS check in the SQL editor: set role authenticated plus a claim, then confirm only completed rows are visible.

 ---

 Open decisions (recommendation first)

 1. Evidence mapping: re-parse the local corpus at run time, check that every stored
    chunk equals its parsed slice and that each file hash equals content_hash, then map by offsets. The alternative, rebuilding text from DB chunks, cannot see page
    boundaries.
 2. Replaced by the relevance rule in (a): a chunk is relevant if it contains a full
    evidence span; overlap counts only for a span no stored chunk contains. Recall counts
    items, not chunks.
 3. Precision@K denominator: K, even when the budget returns fewer chunks.
 4. Rows per run: one row per CLI run; a retrieval run holds all 5 ablations.
 5. Failed runs: saved with status='failed', an error and no metrics. They are visible
    in the DB for audit and hidden from the API and dashboard. Validation or mapping
    errors save nothing; only a failure after retrieval starts saves a failed row.
 6. Read access: any signed-in user, completed runs only, enforced in both the backend
    and RLS.
 7. Playground quota: 1 from the daily query quota per run.
 8. Indexing throughput: in-memory parse, chunk and embed through the real index_document, labeled as excluding DB and Storage writes. A real upload from India
    would be dominated by DB round trips.
 9. Judge scoring: a binary supported/not per claim and per citation; correctness on 3
    levels.
 10. Cache and throttle: cache in eval/.cache/ with environment in the key; default 10
     rpm; abort after 3 consecutive rate-limited items, and at once on a daily-limit 429.
 11. Environment: a required --environment local|ec2 flag, with no auto-detection.
 12. Migration: one file, 003, in commit (a), including the RLS change. You apply it before the first run.

 Verification

 - Every commit:
   - backend: ruff check . && ruff format --check . && pytest
   - frontend: npm run lint && npx prettier --check --end-of-line auto . && npm run test && npm run build
 - (a): run_eval retrieval --check-only (mapping report, nothing saved), then a full run on the eval account, then check the saved row in the SQL editor. Also pytest -m integration.
 - (b): with your OK, one pytest -m gemini -k judge call and one real run_eval answer (calls printed first). Then rerun to confirm everything comes from the cache with 0 calls.
 - (c): use the playground by hand with the defaults and with toggles off; compare it with a chat answer's sources.
 - (d): the dashboard shows the empty state before any run, then the saved runs; the RLS check in SQL.
 - Phases 1-3 must not regress: the existing unit tests stay green, and /api/query behavior is unchanged (it ignores candidates).
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

──────────────────────────────────────────────────────