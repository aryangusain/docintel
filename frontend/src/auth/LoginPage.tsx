import { useId, useState, type FormEvent } from 'react'
import { supabase } from '../lib/supabase'

type Mode = 'login' | 'signup'

export const CONFIRM_EMAIL =
  'Check your email to confirm your account. If you already have one, log in instead.'

export function LoginPage() {
  const [mode, setMode] = useState<Mode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const id = useId()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      if (mode === 'login') {
        const { error } = await supabase.auth.signInWithPassword({ email, password })
        if (error) setError(error.message)
        // On success SIGNED_IN updates the auth state and the router leaves this page.
      } else {
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          options: { emailRedirectTo: window.location.origin },
        })
        if (error) setError(error.message)
        // No session also happens for an existing email, so the wording covers both.
        else if (!data.session) setNotice(CONFIRM_EMAIL)
      }
    } catch {
      setError('Could not reach the sign-in service. Try again.')
    } finally {
      setBusy(false)
    }
  }

  function switchMode() {
    setMode(mode === 'login' ? 'signup' : 'login')
    setError(null)
    setNotice(null)
  }

  const isLogin = mode === 'login'
  return (
    <main className="mx-auto flex min-h-screen max-w-sm flex-col justify-center px-6 py-12">
      <p className="text-small font-semibold text-accent">DocIntel</p>
      <h1 className="mt-1 text-title font-semibold">
        {isLogin ? 'Log in to your library' : 'Create an account'}
      </h1>
      <p className="mt-2 text-muted">Ask questions about your documents and check every source.</p>

      <form
        onSubmit={submit}
        className="mt-8 space-y-4 rounded-lg border border-line bg-paper p-6"
        aria-describedby={error ? `${id}-error` : undefined}
      >
        <div>
          <label htmlFor={`${id}-email`} className="mb-1 block font-medium">
            Email
          </label>
          <input
            id={`${id}-email`}
            className="field"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div>
          <label htmlFor={`${id}-password`} className="mb-1 block font-medium">
            Password
          </label>
          <input
            id={`${id}-password`}
            className="field"
            type="password"
            autoComplete={isLogin ? 'current-password' : 'new-password'}
            minLength={isLogin ? undefined : 6}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>

        <div id={`${id}-error`} role="alert" className="empty:hidden text-danger">
          {error}
        </div>
        <div role="status" className="empty:hidden rounded-md bg-accent-soft px-3 py-2">
          {notice}
        </div>

        <button type="submit" className="btn btn-primary w-full justify-center" disabled={busy}>
          {busy ? 'Please wait…' : isLogin ? 'Log in' : 'Create account'}
        </button>
      </form>

      <p className="mt-4 text-center text-muted">
        {isLogin ? 'New to DocIntel?' : 'Already have an account?'}{' '}
        <button type="button" className="font-medium text-accent underline" onClick={switchMode}>
          {isLogin ? 'Create an account' : 'Log in'}
        </button>
      </p>
    </main>
  )
}
