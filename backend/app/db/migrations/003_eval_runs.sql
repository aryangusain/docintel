-- 003_eval_runs.sql: run kind, environment, question count; completed runs only are readable.
-- Safe to re-run.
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

-- Second layer: signed-in users read completed runs only. Writes: the eval CLI only.
drop policy if exists eval_runs_select_authenticated on public.eval_runs;
drop policy if exists eval_runs_select_completed on public.eval_runs;
create policy eval_runs_select_completed on public.eval_runs
  for select to authenticated
  using (status = 'completed');

commit;

-- Check (expect exactly one row: eval_runs_select_completed, SELECT, {authenticated},
-- (status = 'completed')):
-- select policyname, cmd, roles, qual from pg_policies
-- where schemaname = 'public' and tablename = 'eval_runs';
