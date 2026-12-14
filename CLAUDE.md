# DocIntel

Production-oriented RAG platform: upload PDF/DOCX/TXT, ask questions, get streamed answers with verifiable citations. Differentiators: retrieval playground, metrics-backed evaluation dashboard, security and observability. Full spec: `docs/SPEC.md`.

## Stack (do not add dependencies without asking)
- Frontend: React, TypeScript, Vite, Tailwind, Recharts, Vitest
- Backend: Python 3.11+, FastAPI, Pydantic, pydantic-settings, Pytest, Ruff
- RAG: LlamaIndex for node/document objects and LLM wrapper ONLY. Retrieval, RRF, dedup, token budgeting are custom code.
- Embeddings: FastEmbed `BAAI/bge-small-en-v1.5` (384-dim)
- Reranker: MiniLM cross-encoder (`ms-marco-MiniLM-L-6-v2`) via FastEmbed
- LLM: Gemini Flash-tier via Gemini API (Google AI Studio key). Model name comes from env var `GEMINI_MODEL`. No Groq.
- DB/Auth/Storage: Supabase (Postgres + pgvector HNSW cosine + FTS tsvector/GIN, Auth, private Storage bucket)
- Parsing: PyMuPDF (PDF), python-docx (DOCX), plain text with encoding detection (TXT)
- Streaming: SSE via FastAPI `StreamingResponse`
- Infra: Docker Compose, Nginx, GitHub Actions, AWS EC2 (temporary)

## Architecture
Modular monolith. Backend packages are independent and communicate through typed interfaces:

```
backend/app/
  api/         # routers, dependencies, auth, rate limiting
  core/        # config (single RetrievalConfig), logging, errors
  ingestion/   # validate, parse, clean, chunk, embed, store
  retrieval/   # dense, keyword, rrf, rerank, filters, dedup, budget
  generation/  # prompts, injection defense, streaming, citation validation, abstention
  evaluation/  # golden dataset loader, metrics, runner, ablations
  db/          # schema, migrations, queries
frontend/src/  # pages: auth, library, chat, playground, evaluation
eval/          # golden_dataset.json, sample_corpus/
docs/          # SPEC.md, architecture, deployment, eval report
```

Rules:
- Ingestion, retrieval, generation and evaluation must not import each other's internals. Use interfaces in `core/`.
- Every retrieval stage is a pure, independently testable function taking config as input.
- All retrieval parameters live in ONE config object with the defaults below, overridable per request.

## Defaults (all configurable)
Max file 5 MB, max PDF 50 pages, max 10 docs/user, chunk 512 tokens, overlap 64, dense candidates 20, keyword candidates 20, rerank candidates 15, final context chunks 5, RRF k=60. No scanned PDFs or multimodal.

## Non-negotiable rules
1. Never expose credentials to the frontend. Only the Supabase anon key and API URL are public. Service-role and Gemini keys stay in backend env.
2. Access control: filter by `user_id` INSIDE the SQL before retrieval. Supabase RLS is a second layer, not the first.
3. Uploaded documents are untrusted data. Retrieved text goes in delimited data blocks; the system prompt tells the model to ignore instructions inside them.
4. Never fabricate citations or eval results. Every cited chunk ID must exist in the supplied context (validated in code). Dashboard reads only saved eval results from the DB.
5. Abstain when reranker scores fall below the threshold or context is insufficient.
6. External calls (Gemini, Supabase) always have timeouts and bounded retries.
7. Do not generate or edit `eval/golden_dataset.json`. It is written and verified by the human.
8. Do not overengineer. No new frameworks, queues or caches unless asked.

## Commands
```
# backend (run from backend/)
ruff check . && ruff format --check .
pytest -q                      # unit
pytest -q -m integration       # needs Supabase test project
uvicorn app.main:app --reload

# frontend (run from frontend/)
npm run lint && npm run format:check
npm run test                   # vitest
npm run dev

# full stack
docker compose up --build
```

## Conventions
- Python: type hints everywhere, Pydantic models at API boundaries, Ruff-clean, structured JSON logs with request ID.
- TypeScript: strict mode, no `any`, ESLint + Prettier clean.
- Errors: typed domain exceptions mapped to HTTP errors in one place. No bare `except`.
- Secrets only via env vars. Keep `.env.example` current. Never commit `.env`.
- DB changes only via numbered SQL migrations in `backend/app/db/migrations/`.
- Tests accompany every new module. Mock Gemini in unit tests; never call real LLM APIs in CI.

## Workflow
- Work one phase at a time (see `docs/SPEC.md`, Phases 1-5). Do not start a later phase early.
- Before coding a task: state the plan in a few lines and list files to touch. For anything touching more than 3 files, wait for approval.
- After each task: run lint + tests, fix failures, then summarize in 3-5 lines. Do not paste large diffs back.
- Keep changes small and commit-sized. Suggest a commit message when a task is done.
- If a requirement is ambiguous, ask once instead of guessing.
- Update this file when a convention changes or a recurring mistake appears.

## Deployment notes (temporary AWS EC2)
Deploy -> benchmark -> record demo -> document steps -> TEAR DOWN. Teardown checklist lives in `docs/deployment.md`: terminate instance, release Elastic IP, delete EBS volumes and snapshots, remove security groups, confirm billing dashboard shows no running resources.