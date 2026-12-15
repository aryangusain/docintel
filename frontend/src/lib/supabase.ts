import { createClient } from '@supabase/supabase-js'

// main.tsx checks envProblems() first and only loads the app (and this module) when both are set.
export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL ?? '',
  import.meta.env.VITE_SUPABASE_ANON_KEY ?? '',
)
