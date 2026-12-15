export interface PublicEnv {
  VITE_SUPABASE_URL?: string
  VITE_SUPABASE_ANON_KEY?: string
}

/** Setup problems in the public (VITE_*) config, as readable lines. Empty means ready. */
export function envProblems(env: PublicEnv): string[] {
  const problems: string[] = []
  const url = env.VITE_SUPABASE_URL?.trim()
  if (!url) problems.push('VITE_SUPABASE_URL is not set.')
  else if (!URL.canParse(url)) problems.push('VITE_SUPABASE_URL is not a valid URL.')
  if (!env.VITE_SUPABASE_ANON_KEY?.trim()) problems.push('VITE_SUPABASE_ANON_KEY is not set.')
  return problems
}
