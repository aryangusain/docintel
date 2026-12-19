# DocIntel

[![CI](https://github.com/aryangusain/docintel/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/aryangusain/docintel/actions/workflows/ci.yml)

Upload PDF, DOCX and TXT files, ask questions, and get streamed answers with citations you can check.

## Demo

Demo video: [Watch on YouTube](https://youtu.be/yP9hMdgQBas)

The live deployment was temporary and has been taken down.

## Screenshots

**Landing page**

![Landing page with an example answer and its source](docs/screenshots/landing.png)

**Chat: an answer with citations**

![Chat answer with numbered citations and their source pages](docs/screenshots/chat.png)

**Retrieval playground**

![Playground table with the rank of each chunk in every retrieval stage](docs/screenshots/playground.png)

**Evaluation dashboard**

![Evaluation page with the official retrieval and answer results](docs/screenshots/evaluation.png)

**Documents**

![Document list with the upload area and indexing status](docs/screenshots/documents.png)

## What it does

You upload documents, and DocIntel splits them into chunks and indexes them. When you ask a question, it finds the most relevant chunks and Gemini answers from those only. Each citation opens the passage it came from. If your documents don't contain the answer, the app is designed to say so instead of guessing.

Three things set it apart:

- **Retrieval playground.** For any question, see each chunk's rank and score in semantic, keyword, hybrid and reranked search side by side, the final context, and the time each stage took.
- **Evaluation dashboard.** Retrieval quality, answer quality and latency, measured on a fixed question set. It shows only saved evaluation runs.
- **Security.** Access control inside the SQL, uploaded text treated as untrusted, and citations checked in code. See [Security](#security).

## Architecture

The backend is a modular monolith in FastAPI. Its packages communicate through typed interfaces in `core`. The frontend is React and TypeScript. Supabase provides Postgres (with pgvector), authentication and private file storage.

```mermaid
flowchart LR
    U["Browser<br/>React + TypeScript"]

    subgraph HOST["Docker Compose on EC2"]
        N["Nginx<br/>frontend files, /api proxy, HTTPS"]
        API["FastAPI backend<br/>FastEmbed models on the CPU"]
    end

    subgraph SB["Supabase"]
        AUTH["Auth"]
        PG[("Postgres<br/>pgvector + full-text search")]
        ST[("Storage<br/>private bucket")]
    end

    GEM["Gemini API"]

    U -- "HTTPS" --> N
    U -- "sign in" --> AUTH
    N -- "/api, streamed answers (SSE)" --> API
    API -- "public keys (JWKS)" --> AUTH
    API -- "SQL filtered by user_id" --> PG
    API -- "uploaded files" --> ST
    API -- "answers and judge" --> GEM
```

| Package | Role |
|---|---|
| `api` | Routes, authentication, request size limits |
| `core` | Settings, shared interfaces, errors |
| `ingestion` | Validate, parse, chunk and index uploads |
| `embedding` | Embedding and reranker models (FastEmbed, on the CPU) |
| `retrieval` | Fusion, reranking, deduplication, token budget |
| `generation` | Prompt, Gemini client, output guard, citations |
| `evaluation` | Question set, metrics, LLM judge |
| `db`, `storage` | Postgres queries and migrations, Supabase Storage |

What happens to one question:

```mermaid
flowchart LR
    Q[Question] --> A[Verify JWT]
    A --> B[Daily quota]
    B --> C[Retrieval pipeline]
    C --> D{Relevant enough?}
    D -- no --> R[Refuse]
    D -- yes --> E[Gemini]
    E --> F[Output guard and<br/>citation validation]
    F --> S[Stream to the browser, SSE]
    R --> S
```

Each user has a daily question quota (100 by default). Playground runs count toward it.

## Retrieval pipeline

1. **Search:** 20 chunks by meaning (dense vectors, `bge-small-en-v1.5`) and 20 by keyword (Postgres full-text search), in one database call.
2. **Fusion:** the two lists are merged with Reciprocal Rank Fusion (RRF, k=60).
3. **Reranking:** a MiniLM cross-encoder scores the top 15.
4. **Deduplication:** repeated chunks are dropped.
5. **Final context:** the best 5 chunks, within a 3000-token budget.

If the top reranker score is below -8.5, the app refuses without calling Gemini. Gemini can also reply that the sources don't contain the answer, and the app then refuses too.

These defaults live in one config object. Every value except the refusal threshold can be changed per request, and the playground uses this.

## Security

- **Authentication:** Supabase JWTs are verified against the project's public keys (JWKS). Only ES256 and RS256 are accepted, and any error means no access.
- **Access control:** every search filters by `user_id` inside the SQL, before retrieval. Row Level Security is a second layer.
- **Prompt injection:** uploaded text is untrusted. It goes to the model in blocks delimited by random tags, with the instruction to ignore any commands inside. An output guard keeps internal markers out of the answer.
- **Citations:** each cited number must match a chunk that was given to the model. Citation details come from the database, never from the model.
- **Uploads:** checked for type, magic bytes, size (5 MB), PDF pages (50) and documents per user (10).
- **Secrets:** the Supabase secret key and the Gemini key stay in the backend. The frontend gets only public values.
- **Transport:** the deployment used HTTPS with HSTS (one day).

## Evaluation

### Method

- **Questions:** 42 hand-written questions over a [7-file corpus](eval/sample_corpus/README.md).
- **Retrieval:** Recall@K, Precision@K and MRR on the answerable questions, with ablations that add one stage at a time.
- **Answers:** an LLM judge scores faithfulness (are the claims supported by the sources?), citation accuracy (do the cited sources support them?) and correctness against the expected answer.
- **Speed:** latency per stage and indexing throughput.

### Official results

Official results (AWS EC2 t3.small, eu-west-1, the database's region; 18 Dec 2026; gemini-3.5-flash-lite).

On 42 hand-written questions (36 answerable, 6 unanswerable), DocIntel answered 33 of the 36 answerable questions correctly and refused all 6 unanswerable ones. Of the other three: one answer covered only one part of a two-part question; in one, the model replied that the sources did not contain the answer, although the judge found it in them; and one question that needed information from several documents was wrongly refused.

Faithfulness was 99.3% and citation accuracy 97.5% on 35 answers, graded by the same Gemini model that wrote them. I checked the judge's verdicts on 12 answers (the incorrect and partial answers and 10 correct ones) and agreed with all 12.

**Retrieval** (all stages): Recall@1 0.597, Recall@3 0.824, Recall@5 0.912, Precision@1 0.667, Precision@3 0.315, Precision@5 0.211, MRR 0.778. Hybrid fusion (RRF) helped most; reranking made little difference and deduplication none on this small set. One question is worth 0.028.

| Ablation | R@1 | R@3 | R@5 | P@1 | P@3 | P@5 | MRR |
|---|---|---|---|---|---|---|---|
| dense | 0.602 | 0.764 | 0.875 | 0.667 | 0.296 | 0.206 | 0.762 |
| +keyword | 0.602 | 0.769 | 0.875 | 0.667 | 0.296 | 0.206 | 0.756 |
| +rrf | 0.593 | 0.833 | 0.917 | 0.639 | 0.315 | 0.211 | 0.765 |
| +rerank | 0.597 | 0.824 | 0.912 | 0.667 | 0.315 | 0.211 | 0.778 |
| +dedup | 0.597 | 0.824 | 0.912 | 0.667 | 0.315 | 0.211 | 0.778 |

**Latency:**

| Stage | P50 (ms) | P95 (ms) |
|---|---|---|
| Search | 39 | 64 |
| Rerank | 2402 | 2921 |
| Retrieval total | 2535 | 3077 |
| First token | 640 | 3121 |
| Generation | 858 | 3121 |
| End to end | 3384 | 6044 |

- End to end excludes auth, quota checks and network.
- Reranking runs on the CPU and is the slowest stage on the 2-vCPU t3.small.
- For refusals, first token is the time until the refusal was decided.
- With 41 answers, P95 is the third-slowest answer.
- The first attempt at the answer run hit Gemini 503 errors on 2 answers; it was marked failed (not deleted) and rerun, reusing the 39 finished answers from the cache with the timings measured in that attempt on the same server, the same day.

**Indexing:** 7 documents, 152 PDF pages, 234 chunks in 140.6 s (1.7 chunks/s), CPU-bound.

### Limits of this evaluation

- Small question set: one question moves Recall by about 0.028.
- The judge is the same model that wrote the answers.
- The abstention threshold rule was changed after the golden scores had been seen once.
- The four AsterVale documents are AI-generated (fictional company); the questions and expected answers were written and verified by hand.
- One run, one model, one corpus; results are not a general benchmark.

## Running locally

You need a Supabase project and a Gemini API key from Google AI Studio.

1. In the Supabase SQL editor, run the three files in `backend/app/db/migrations/` in order.
2. Copy `.env.example` to `.env` and fill in the Supabase and Gemini values.

### With Docker

Serves the app on http://localhost. `DATABASE_URL` must be the Supabase **Session pooler** URL if your Docker network has no IPv6.

```
docker compose up --build
```

### Without Docker

You need Python 3.13 and Node 24. Also copy `frontend/.env.example` to `frontend/.env` and fill in the two public Supabase values.

```
# backend
cd backend
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app

# frontend, in a second terminal
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173. Don't use uvicorn's `--reload`: every restart marks documents that are still being indexed as failed. The models are downloaded on first use.

### Tests and CI

```
# in backend/
ruff check . && ruff format --check .
pytest

# in frontend/
npm run lint && npm run format:check
npm run test
npm run build
```

GitHub Actions runs all of these and builds both Docker images, on pull requests to `main` and pushes to it. Gemini is mocked in CI. Integration tests need a real Supabase project and run only by hand.

## Deployment

The app ran on one AWS EC2 t3.small in eu-west-1, the same region as the database. Docker Compose ran two containers: the backend, and Nginx serving the frontend and proxying the API. Certificates came from Let's Encrypt. The full steps, including the official evaluation and the teardown, are in [docs/deployment.md](docs/deployment.md).

## Known limitations

- Questions that combine several documents are the weakest area (the one wrong refusal); whole-document comparisons ("difference between rfc9111 and rfc9112") are refused.
- Keyword search treats "rfc9112" and "RFC 9112" as different.
- The reranker reads at most 512 tokens of question plus chunk, so the end of a long chunk can be cut. Beyond about 60 question tokens, the chunk overlap no longer covers the loss. This affects ranking and the refusal score; Gemini still gets the whole chunk.
- A DOCX section's heading is only in its first chunk's text.
- Deduplication drops copies that differ only in ordinary words.
- Single backend process (indexing runs in-process); no scanned PDFs or images.

## Future enhancements

- Rate limiting (slowapi) beyond the daily quota
- Request IDs and structured JSON logs
- Content-Security-Policy
- Splitting multi-document questions into separate searches
- Automatic certificate renewal

## Project structure

```
backend/app/       the FastAPI backend (packages above)
backend/scripts/   evaluation and threshold calibration
backend/tests/     unit and integration tests
frontend/src/      pages: landing, auth, documents, chat, playground, evaluation
frontend/nginx/    Nginx configuration
eval/              question set and corpus description
docs/              deployment guide, spec and screenshots
```

Licensed under the [MIT License](LICENSE).
