# DocIntel: Project Spec

## 1. What it does
DocIntel lets users upload PDF, DOCX and TXT files, then ask questions and get streamed answers grounded in those files, with verifiable citations. Differentiators: a retrieval debugging playground and a metrics-backed evaluation dashboard built on a manually verified golden dataset.

## 2. Constraints (all configurable)
Max file 5 MB. Max PDF 50 pages. Max 10 docs/user. Chunk 512 tokens, overlap 64. Dense candidates 20. Keyword candidates 20. Rerank candidates 15. Final context chunks 5. RRF k=60. No scanned PDFs or multimodal.

## 3. Features (build in this order)

### Phase 1: Basic RAG (end-to-end before anything advanced)
1. Supabase Auth login/registration; backend validates the JWT on every request.
2. Upload validation: type allowlist (PDF/DOCX/TXT), MIME and magic-byte check, size, page and per-user limits.
3. Parse, clean and extract metadata (filename, page or section, title).
4. Structure-aware chunking (headings/pages), configurable size and overlap.
5. Embed and store in pgvector; indexing status (`pending/indexing/ready/failed`); SHA-256 duplicate detection; delete removes file, chunks and vectors.
6. Dense retrieval, then grounded generation with SSE streaming and citations (document, page/section, excerpt).

### Phase 2: Advanced retrieval
7. Keyword search (PostgreSQL FTS, `tsvector` + GIN), top 20.
8. Hybrid search with custom RRF (k configurable).
9. Cross-encoder reranking of the top 15 fused candidates.
10. Metadata filtering, context deduplication, token-budget trimming, final top 5.
11. All retrieval parameters in one config object, overridable per request.

### Phase 3: Generation safety
12. Abstention when reranker scores are below threshold or the answer is unsupported.
13. Prompt-injection defense: delimited data blocks, system-prompt instruction, output validation.
14. Citation validation: every cited chunk ID must exist in the supplied context.
15. Clickable citations open the source at the right page (PDF) or highlighted chunk (DOCX/TXT).

### Phase 4: Playground and evaluation
16. Playground: semantic, keyword, hybrid and reranked retrieval side by side; chunks, scores, ranks before/after RRF and reranking; final LLM context; per-stage latency.
17. Golden dataset (JSON): about 30-50 manually verified Q-to-relevant-chunk/answer pairs over a fixed sample corpus. Written by the human, not generated.
18. Eval runner: Recall@K, Precision@K, MRR, faithfulness (LLM-as-judge), citation accuracy, P50/P95 latency, indexing throughput. Strategy comparison and ablations (dense, +keyword, +RRF, +rerank, +dedup). Results saved to DB; dashboard reads only saved results.

### Phase 5: Hardening and deployment
19. Rate limiting and daily quotas per user, structured JSON logs, request IDs, timeouts and bounded retries on Gemini/Supabase calls.
20. Access control: filter by `user_id` inside the SQL before retrieval; Supabase RLS as a second layer.
21. Pytest (unit plus integration), Vitest, Ruff, ESLint, Prettier, GitHub Actions CI, Docker Compose, Nginx, EC2 deploy, benchmark, demo, teardown.

Deferred: rate limiting with `slowapi`, request IDs and structured JSON logs (see README, Future enhancements).

## 4. Tech stack per requirement

| Requirement | Technology |
|---|---|
| UI | React + TypeScript + Vite + Tailwind; Recharts |
| API | FastAPI + Pydantic (`pydantic-settings`) |
| Auth | Supabase Auth (JWT verified in FastAPI) |
| File storage | Supabase Storage (private bucket, signed URLs) |
| Parsing | PyMuPDF / python-docx / plain text with encoding detection |
| Chunking | Custom structure-aware chunker, tokens counted with the bge tokenizer |
| Embeddings | FastEmbed, `BAAI/bge-small-en-v1.5` (384-dim) |
| Vector search | pgvector, HNSW index, cosine distance |
| Keyword search | PostgreSQL FTS (`tsvector`, GIN, `ts_rank_cd`) |
| Fusion | Custom RRF in plain Python |
| Reranking | MiniLM cross-encoder (`ms-marco-MiniLM-L-6-v2`) via FastEmbed |
| Orchestration | LlamaIndex for node/document objects only; retrieval logic custom; Gemini called directly via `google-genai` |
| LLM | Gemini Flash-Lite tier via Gemini API (default `gemini-3.5-flash-lite`, model name in env var) |
| Streaming | SSE (`StreamingResponse`) |
| Rate limits | `slowapi` plus a usage table in Postgres |
| Evaluation | Custom Python package, results stored in Postgres |
| Tests / quality | Pytest, Vitest, Ruff, ESLint, Prettier |
| Infra | Docker Compose, Nginx, GitHub Actions, AWS EC2 |

## 5. Known issues to keep in mind
- Gemini only. API access needs a free Google AI Studio key; Add caching and throttling for eval runs.
- EC2 memory may be tight on 1 GB; plan for 2 GB during the benchmark window.
- DOCX has no real page numbers: cite the section heading.
- Supabase free projects pause after inactivity.