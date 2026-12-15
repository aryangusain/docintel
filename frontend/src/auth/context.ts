import { createContext, useContext } from 'react'
import type { Session } from '@supabase/supabase-js'

export interface AuthUser {
  id: string
  email: string
}

export type AuthState =
  { status: 'loading' } | { status: 'signedOut' } | { status: 'signedIn'; user: AuthUser }

export const AuthContext = createContext<AuthState>({ status: 'loading' })

export function useAuth(): AuthState {
  return useContext(AuthContext)
}

/**
 * The next state, keeping the previous object when the user is unchanged. supabase-js fires
 * SIGNED_IN again on tab focus and TOKEN_REFRESHED on refresh; returning the same object means
 * neither re-renders, remounts, refetches nor aborts anything.
 */
export function nextAuthState(prev: AuthState, session: Session | null): AuthState {
  const user = session?.user
  if (!user) return prev.status === 'signedOut' ? prev : { status: 'signedOut' }
  const email = user.email ?? ''
  if (prev.status === 'signedIn' && prev.user.id === user.id && prev.user.email === email) {
    return prev
  }
  return { status: 'signedIn', user: { id: user.id, email } }
}
