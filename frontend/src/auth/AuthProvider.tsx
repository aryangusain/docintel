import { useEffect, useState, type ReactNode } from 'react'
import { supabase } from '../lib/supabase'
import { AuthContext, nextAuthState, type AuthState } from './context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: 'loading' })

  useEffect(() => {
    // INITIAL_SESSION arrives first, so this also ends the loading state. Synchronous on
    // purpose: awaiting a supabase call inside this callback can deadlock supabase-js.
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      setState((prev) => nextAuthState(prev, session))
    })
    return () => data.subscription.unsubscribe()
  }, [])

  return <AuthContext value={state}>{children}</AuthContext>
}
