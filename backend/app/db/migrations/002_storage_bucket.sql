-- 002_storage_bucket.sql: private Storage bucket for uploaded documents.
-- Apply manually in the Supabase SQL editor. Idempotent.
--
-- * The bucket id must equal SUPABASE_STORAGE_BUCKET (Settings.supabase_storage_bucket,
--   default 'documents'). Change both together.
-- * file_size_limit must match MAX_FILE_SIZE_MB (Settings.max_file_size_mb, default 5 MB
--   = 5242880 bytes). Change both together.
-- * No storage.objects policies are created: anon and authenticated users get no access.
--   Only the backend's secret key (service_role, bypasses policies) reads and writes.

begin;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'documents',
  'documents',
  false,
  5242880,
  array[
    'application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'text/plain'
  ]
)
on conflict (id) do update
  set public             = false,
      file_size_limit    = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

commit;
