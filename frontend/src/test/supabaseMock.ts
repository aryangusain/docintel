// Stand-in for src/lib/supabase in tests: vi.mock('../lib/supabase', () => import(...)).
import type { Session } from '@supabase/supabase-js'
import { vi } from 'vitest'

type Listener = (event: string, session: Session | null) => void

const listeners = new Set<Listener>()
let current: Session | null = null

export function makeSession(id = 'user-1', email = 'ada@example.com', token = 'token-1'): Session {
  return { access_token: token, user: { id, email } } as unknown as Session
}

export function emitAuth(event: string, session: Session | null) {
  current = session
  listeners.forEach((listener) => listener(event, session))
}

export function resetAuth(session: Session | null) {
  listeners.clear()
  current = session
}

export const supabase = {
  auth: {
    getSession: vi.fn(async () => ({ data: { session: current }, error: null })),
    onAuthStateChange: vi.fn((listener: Listener) => {
      listeners.add(listener)
      queueMicrotask(() => listener('INITIAL_SESSION', current))
      return { data: { subscription: { unsubscribe: () => listeners.delete(listener) } } }
    }),
    signInWithPassword: vi.fn(),
    signUp: vi.fn(),
    signOut: vi.fn(async () => {
      emitAuth('SIGNED_OUT', null)
      return { error: null }
    }),
  },
}
