# DocIntel

Production-oriented RAG platform: upload PDF/DOCX/TXT, ask questions, get streamed answers with verifiable citations. Differentiators: retrieval playground, metrics-backed evaluation dashboard, security and observability. Full spec: `docs/SPEC.md`.

## Stack (do not add dependencies without asking)
- Frontend: React, TypeScript (strict), Vite, Tailwind CSS v4 (via `@tailwindcss/vite`, no tailwind.config.js), Recharts, react-router-dom, @supabase/supabase-js, lucide-react, @fontsource-variable/ibm-plex-sans, @fontsource/ibm-plex-mono, Vitest + Testing Library
- Backend: Python 3.13.15 (CI and local must both stay on 3.13), FastAPI, Pydantic, pydantic-settings, Pytest (asyncio_mode=auto), Ruff
- Node: 24.21.0 (CI and local must both stay on Node 24)
- RAG: LlamaIndex for node/document objects ONLY. Retrieval, RRF, dedup, token budgeting are custom code. The LLM uses `google-genai` directly behind the `core/llm.py` protocol, not the LlamaIndex LLM wrapper.
- Embeddings: FastEmbed `BAAI/bge-small-en-v1.5` (384-dim)
- Reranker: MiniLM cross-encoder (`ms-marco-MiniLM-L-6-v2`) via FastEmbed
- LLM: Gemini API (Google AI Studio key, `google-genai` SDK). Default model `gemini-3.5-flash-lite` (Flash-Lite tier, free-tier eligible; chosen for first-token latency, `gemini-3.8-flash` gave 503s and timeouts). The model name ALWAYS comes from `Settings.gemini_model` (env var `GEMINI_MODEL`, default only in config.py and `.env.example`); never hardcode it elsewhere. `gemini-4-hydrogen` is a supported drop-in alternative but is paid-tier only on the free key, so do not default to it. Keep the thinking/reasoning level low and configurable (single config value: low/medium/high; minimal is not offered) to control latency and token use. SDK retries and automatic stream continuation stay off: our client retries only before the first token.
- DB/Auth/Storage: Supabase (Postgres + pgvector HNSW cosine + FTS tsvector/GIN, Auth, private Storage bucket)
- Parsing: PyMuPDF (PDF), python-docx (DOCX), plain text with `charset-normalizer` (TXT)
- Streaming: SSE via FastAPI `StreamingResponse`
- Infra: Docker Compose, Nginx, GitHub Actions, AWS EC2 (temporary)

## Architecture
Modular monolith. Backend packages are independent and communicate through typed interfaces:

```
backend/app/
  api/         # routers, dependencies, auth, rate limiting
  core/        # config (single RetrievalConfig), logging, errors
  ingestion/   # validate, parse, clean, chunk, background indexing worker
  retrieval/   # dense, keyword, rrf, rerank, filters, dedup, budget
  generation/  # prompts, injection defense, streaming, citation validation, abstention
  evaluation/  # golden dataset loader, metrics, runner, ablations
  db/          # schema, migrations, queries
  storage/     # Supabase Storage client (implements core FileStorage)
  embedding/   # FastEmbed model + tokenizer (implements core Embedder; shared by ingestion and retrieval)
backend/tests/{unit,integration}/
frontend/src/  # pages: auth, library, chat, playground, evaluation; src/test/ for test setup
eval/          # golden_dataset.jsonl, sample_corpus/
docs/          # SPEC.md, architecture, deployment, eval report
```

Rules:
- Ingestion, retrieval, generation and evaluation must not import each other's internals. Use interfaces in `core/`.
- Every retrieval stage is a pure, independently testable function taking config as input.
- All retrieval parameters live in ONE config object with the defaults below, overridable per request.

## Defaults (all configurable)
Max file 5 MB, max PDF 50 pages, max 10 docs/user, chunk 512 tokens, overlap 64, dense candidates 20, keyword candidates 20, rerank candidates 15, final context chunks 5, RRF k=60. No scanned PDFs or multimodal.

## Non-negotiable rules
1. Never expose credentials to the frontend. Only the Supabase anon key and API URL are public (`VITE_*`). The Supabase secret key (`sb_secret_...`) and the Gemini key stay in backend env.
2. Access control: filter by `user_id` INSIDE the SQL before retrieval. Supabase RLS is a second layer, not the first.
3. Uploaded documents are untrusted data. Retrieved text goes in delimited data blocks; the system prompt tells the model to ignore instructions inside them.
4. Never fabricate citations or eval results. Every cited chunk ID must exist in the supplied context (validated in code). Dashboard reads only saved eval results from the DB.
5. Abstain when reranker scores fall below the threshold or context is insufficient.
6. External calls (Gemini, Supabase) always have timeouts and bounded retries.
7. Do not generate or edit `eval/golden_dataset.jsonl`. It is written and verified by the human.
8. Do not overengineer. No new frameworks, queues or caches unless asked.
9. These rules and `docs/SPEC.md` override any "minimal code" preference (e.g. PonyTail). Never trim validation, access control, citation checking or injection defense.

## Commands
```
# backend (run from backend/, venv active)
ruff check . && ruff format --check .
pytest                         # unit only (integration is deselected by default)
pytest -m integration          # needs Supabase test project
pytest -m gemini               # real Gemini call, spends quota (never in CI)
uvicorn app.main:app           # no --reload: a restart marks indexing documents as failed

# frontend (run from frontend/)
npm run lint && npm run format:check
npm run test                   # vitest run
npm run build
npm run dev

# full stack (Phase 5)
docker compose up --build
```

Evaluation checks (by hand):
- After retrieval-eval changes: `pytest -m integration`.
- RLS on eval_runs: in the SQL editor, `set role authenticated` with a `request.jwt.claims` sub, then confirm only completed rows are visible.
- Real Gemini eval runs: the CLI prints the planned calls first and needs the human's OK; a rerun must then show 0 live calls (all from eval/.cache/).
- An answer run with verdicts missing because of provider errors is incomplete: rerun it from the cache, then mark the incomplete run `failed` in the SQL editor. Never delete a run.

## UI design rules (frontend)
- Dark only (`color-scheme: dark`), no theme toggle, no light styles. Tokens live once in `frontend/src/index.css` (`@theme`): bg, surface, raised, text, muted, control, divider, evidence, danger, success, info. Use them; no new hex values in components.
- Evidence yellow (`evidence`) is ONLY for citations and highlighted source text. Never for brand, buttons, links or focus. Focus ring is `info`; primary buttons are `text` on `bg`.
- Fonts: IBM Plex Sans for UI; IBM Plex Mono (`data` utility) only for data: sizes, pages, scores, latency, dates. Self-hosted via @fontsource, no remote assets.
- Icons: lucide-react, only where they help scanning, `aria-hidden` next to visible text or an `aria-label` on icon-only buttons.
- Dense tool UI: tables over card grids, left-aligned, no cards inside cards. Radius 6px or less. No gradients, glows, glass blur, pill shapes everywhere, emoji, oversized headings, slogans or centered marketing text.
- Motion only as feedback, under 200 ms; continuous indicators (indexing spinner) are `motion-safe:` only.
- WCAG AA text contrast, control borders 3:1 (`divider` is decorative only), visible focus on every control. Shared controls: `btn`, `btn-primary`, `btn-danger`, `btn-ghost`, `field`; confirmations use `components/ConfirmDialog` (native `<dialog>`), never `window.confirm`.
- App shell: left sidebar (top bar on small screens); Playground and Evaluation get nav entries in Phase 4.
- Untrusted text (answers, snippets, filenames, questions, errors) is rendered as React elements and text nodes only; never `dangerouslySetInnerHTML` (ESLint bans it). Answers alone go through `chat/format.ts` + `FormattedAnswer`, which supports ONLY paragraphs, **bold**, flat bullet (`*`/`-`) and flat numbered lists (keeping the model's numbers); links, images, HTML, code, tables and headings stay literal. Partial input must render safely (unclosed `**` stays text). Snippets, filenames and questions stay plain. The system prompt asks for the same subset; change both together.
- Chat layout: only the conversation scrolls; reading column about 70ch; question box outside the scroll area on a solid background. Question in a right-aligned `raised` block, answer full width with no box, 16px/1.7. Citation markers are one `[n]` button, never wrapping; the single open one is `evidence` background with `bg` text. Sources open in a docked 400px right column from 1024px (inline below), with a fixed header and only the passage scrolling; Escape or close returns focus to the citation.

## Conventions
- Python: type hints everywhere, Pydantic models at API boundaries, Ruff-clean (rules E,F,I,B,UP,S; line length 100), structured JSON logs with request ID.
- PDF parsing: `import pymupdf` (never `import fitz`, it is deprecated).
- TypeScript: strict mode, no `any`, ESLint + Prettier clean (no semicolons, single quotes).
- Errors: typed domain exceptions mapped to HTTP errors in one place. No bare `except`.
- Secrets only via env vars. Keep `.env.example` current. Never read or commit `.env`.
- DB changes only via numbered SQL migrations in `backend/app/db/migrations/`. The human applies them in the Supabase SQL editor; never ask for the database password.
- Auth: Supabase JWTs are verified locally against the project's JWKS (ES256/RS256, algorithms pinned, never HS256). There is no JWT secret setting. Required claims: exp, sub (UUID), aud=authenticated, iss=<SUPABASE_URL>/auth/v1, role=authenticated. Fail closed on any error. Never log tokens.
- Dependencies: after adding a package, update `backend/requirements.txt` (pinned) or `frontend/package.json` AND the lockfile, so CI (`npm ci`, `pip install -r`) works on Linux.
- Tests accompany every new module. Mock Gemini in unit tests; never call real LLM APIs in CI.
- CI must stay green: ruff, pytest (unit), eslint, prettier, vitest, build.
- Golden results are reported, never tuned on: never change a config value, prompt or threshold because of golden results.
- Eval runs from EC2 are the official numbers; local runs are labeled "local, not official" and never quoted as official.
- `app/evaluation/` imports only `core/`. All wiring of the real retriever, answer_events, parser and indexer lives in `scripts/run_eval.py`, a composition root like `app/main.py`.

## Workflow
- Work one phase at a time (see `docs/SPEC.md`, Phases 1-5). Do not start a later phase early. Current branch per phase, e.g. `phase-1-basic-rag`.
- Before coding a task: state the plan in a few lines and list files to touch. For anything touching more than 3 files, wait for approval.
- After each task: run lint + tests, fix failures, then summarize in 3-5 lines. Do not paste large diffs back.
- Keep changes small and commit-sized. Suggest a commit message when a task is done.
- If a requirement is ambiguous, ask once instead of guessing.
- Update this file when a convention changes or a recurring mistake appears.

## Deployment notes (temporary AWS EC2)
Deploy -> benchmark -> record demo -> document steps -> TEAR DOWN. Teardown checklist lives in `docs/deployment.md`: terminate instance, release Elastic IP, delete EBS volumes and snapshots, remove security groups, confirm billing dashboard shows no running resources. Set an AWS billing alarm before launching anything.
Region: the EC2 instance MUST be in eu-west-1, the Supabase database's region. Run benchmarks only from that instance: from elsewhere (e.g. India) DB round trips dominate (measured 2736 ms before the LLM call).