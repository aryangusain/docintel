-- 001_init.sql: initial DocIntel schema.
-- Apply manually in the Supabase SQL editor. Runs in one transaction.
--
-- Access model:
--   * The backend connects with the service role / DATABASE_URL (bypasses RLS) and
--     ALWAYS filters by user_id inside its own SQL. That is the primary control.
--   * RLS below is the second layer: authenticated users may only SELECT their own
--     rows; there are no write policies, so all writes go through the backend.
--   * anon gets no policies, hence no access.

begin;

-- ---------------------------------------------------------------------------
-- Extensions
-- ---------------------------------------------------------------------------
create extension if not exists vector with schema extensions;

-- ---------------------------------------------------------------------------
-- Shared trigger function
-- ---------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := pg_catalog.now();
  return new;
end;
$$;

-- ---------------------------------------------------------------------------
-- documents
-- ---------------------------------------------------------------------------
create table if not exists public.documents (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references auth.users (id) on delete cascade,
  filename      text not null,
  mime_type     text not null,
  size_bytes    bigint not null check (size_bytes > 0),
  page_count    integer check (page_count is null or page_count > 0),
  title         text,
  storage_path  text not null,
  content_hash  text not null check (content_hash ~ '^[0-9a-f]{64}$'),
  status        text not null default 'pending'
                check (status in ('pending', 'indexing', 'ready', 'failed')),
  error_message text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint documents_user_hash_key unique (user_id, content_hash),
  constraint documents_id_user_key unique (id, user_id)
);

comment on column public.documents.content_hash is
  'Lowercase hex SHA-256 of the uploaded file bytes; unique per user for duplicate detection.';
comment on column public.documents.page_count is 'Number of pages for PDFs; null for DOCX/TXT.';

create index if not exists documents_user_created_idx
  on public.documents (user_id, created_at desc);

create or replace trigger documents_set_updated_at
  before update on public.documents
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- chunks
-- ---------------------------------------------------------------------------
create table if not exists public.chunks (
  id          uuid primary key default gen_random_uuid(),
  document_id uuid not null,
  user_id     uuid not null,
  chunk_index integer not null check (chunk_index >= 0),
  page_number integer check (page_number is null or page_number > 0),
  section     text,
  char_start  integer not null check (char_start >= 0),
  char_end    integer not null,
  text        text not null,
  token_count integer not null check (token_count > 0),
  embedding   extensions.vector(384) not null,
  tsv         tsvector generated always as (to_tsvector('english'::regconfig, text)) stored,
  created_at  timestamptz not null default now(),
  constraint chunks_char_range_check check (char_end > char_start),
  constraint chunks_document_index_key unique (document_id, chunk_index),
  -- Composite FK: a chunk's user_id must equal its document's owner.
  -- Deleting a document removes its chunks (and therefore their vectors).
  constraint chunks_document_user_fkey foreign key (document_id, user_id)
    references public.documents (id, user_id) on delete cascade
);

comment on column public.chunks.char_start is
  'Start offset (inclusive) into the cleaned full-document text.';
comment on column public.chunks.char_end is
  'End offset (exclusive) into the cleaned full-document text.';
comment on column public.chunks.page_number is
  'Page (1-based) where the chunk starts; null for DOCX/TXT.';
comment on column public.chunks.tsv is
  'English FTS vector; keyword queries must also use the ''english'' config.';

create index if not exists chunks_embedding_hnsw_idx
  on public.chunks using hnsw (embedding extensions.vector_cosine_ops);

create index if not exists chunks_tsv_gin_idx
  on public.chunks using gin (tsv);

create index if not exists chunks_user_document_idx
  on public.chunks (user_id, document_id);

-- ---------------------------------------------------------------------------
-- usage (daily per-user counters for quotas)
-- ---------------------------------------------------------------------------
create table if not exists public.usage (
  user_id      uuid not null references auth.users (id) on delete cascade,
  usage_date   date not null default current_date,
  query_count  integer not null default 0 check (query_count >= 0),
  upload_count integer not null default 0 check (upload_count >= 0),
  tokens_in    integer not null default 0 check (tokens_in >= 0),
  tokens_out   integer not null default 0 check (tokens_out >= 0),
  updated_at   timestamptz not null default now(),
  primary key (user_id, usage_date)
);

create or replace trigger usage_set_updated_at
  before update on public.usage
  for each row execute function public.set_updated_at();

-- ---------------------------------------------------------------------------
-- eval_runs (global: runs are over the fixed sample corpus, not user data)
-- ---------------------------------------------------------------------------
create table if not exists public.eval_runs (
  id              uuid primary key default gen_random_uuid(),
  status          text not null default 'running'
                  check (status in ('running', 'completed', 'failed')),
  strategy        text not null,
  config          jsonb not null,
  llm_model       text,
  dataset_version text not null,
  git_sha         text,
  metrics         jsonb not null default '{}'::jsonb,
  per_query       jsonb,
  error_message   text,
  created_at      timestamptz not null default now(),
  finished_at     timestamptz
);

comment on column public.eval_runs.config is 'Snapshot of the RetrievalConfig used for the run.';
comment on column public.eval_runs.dataset_version is 'Hash of eval/golden_dataset.json used.';

create index if not exists eval_runs_created_idx
  on public.eval_runs (created_at desc);

-- ---------------------------------------------------------------------------
-- Row Level Security (second layer)
-- ---------------------------------------------------------------------------
alter table public.documents enable row level security;
alter table public.chunks    enable row level security;
alter table public.usage     enable row level security;
alter table public.eval_runs enable row level security;

drop policy if exists documents_select_own on public.documents;
create policy documents_select_own on public.documents
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists chunks_select_own on public.chunks;
create policy chunks_select_own on public.chunks
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists usage_select_own on public.usage;
create policy usage_select_own on public.usage
  for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists eval_runs_select_authenticated on public.eval_runs;
create policy eval_runs_select_authenticated on public.eval_runs
  for select to authenticated
  using (true);

commit;
