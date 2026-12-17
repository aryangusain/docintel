import { useId, useRef, useState, type FormEvent } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { SHELL_INSET, Wordmark } from '../components/Wordmark'
import { supabase } from '../lib/supabase'

type Mode = 'login' | 'signup'
type Outcome = 'confirm' | 'exists' | null

export const CONFIRM_EMAIL = 'Check your email to confirm your account.'
export const ACCOUNT_EXISTS = 'An account with this email already exists.'
export const LINK_EXPIRED =
  'This confirmation link has expired or was already used. Log in if you confirmed your account, or create it again to get a new link.'
export const LINK_INVALID =
  'This confirmation link is not valid. Log in, or create your account again to get a new link.'

/**
 * A failed email link returns here with error details in the hash (implicit flow) or the
 * query (PKCE). Only our own wording is shown: the URL's error_description can be crafted.
 */
function linkError(search: string, hash: string): string | null {
  const params = [new URLSearchParams(search), new URLSearchParams(hash.replace(/^#/, ''))]
  const code = params.map((p) => p.get('error_code')).find(Boolean)
  const error = params.map((p) => p.get('error')).find(Boolean)
  if (!code && !error) return null
  return code === 'otp_expired' ? LINK_EXPIRED : LINK_INVALID
}

export function LoginPage() {
  const [params] = useSearchParams()
  const location = useLocation()
  const [mode, setMode] = useState<Mode>(params.get('mode') === 'signup' ? 'signup' : 'login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(() => linkError(location.search, location.hash))
  const [outcome, setOutcome] = useState<Outcome>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const id = useId()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setOutcome(null)
    try {
      if (mode === 'login') {
        const { error } = await supabase.auth.signInWithPassword({ email, password })
        if (error) setError(error.message)
        // On success SIGNED_IN updates the auth state and the router leaves this page.
      } else {
        const { data, error } = await supabase.auth.signUp({
          email,
          password,
          // /login sends a confirmed (signed-in) user on to /documents and explains a bad link.
          options: { emailRedirectTo: `${window.location.origin}/login` },
        })
        // With email confirmation on, an existing email returns a user with no identities.
        if (
          error?.code === 'user_already_exists' ||
          (!error && data.user?.identities?.length === 0)
        )
          setOutcome('exists')
        else if (error) setError(error.message)
        else if (!data.session) setOutcome('confirm')
      }
    } catch {
      setError('Could not reach the sign-in service. Try again.')
    } finally {
      setBusy(false)
    }
  }

  function switchTo(next: Mode) {
    setMode(next)
    setError(null)
    setOutcome(null)
    setPassword('')
  }

  function logInInstead() {
    switchTo('login') // keeps the typed email
    passwordRef.current?.focus()
  }

  const isLogin = mode === 'login'
  return (
    <div className="relative grid min-h-screen lg:grid-cols-2">
      <header className={`absolute top-0 left-0 ${SHELL_INSET}`}>
        <Wordmark />
      </header>
      <main className="flex flex-col justify-center px-6 py-12 sm:px-12">
        <div className="w-full max-w-sm">
          <h1 className="text-title font-semibold">{isLogin ? 'Log in' : 'Create an account'}</h1>

          <form
            onSubmit={submit}
            className="mt-6 space-y-4"
            aria-describedby={error ? `${id}-error` : undefined}
          >
            <div>
              <label htmlFor={`${id}-email`} className="mb-1 block font-medium">
                Email
              </label>
              <input
                id={`${id}-email`}
                className="field"
                name="email"
                type="email"
                autoComplete="email"
                spellCheck={false}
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
                ref={passwordRef}
                className="field"
                name="password"
                type="password"
                autoComplete={isLogin ? 'current-password' : 'new-password'}
                minLength={isLogin ? undefined : 6}
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>

            <p id={`${id}-error`} role="alert" className="text-danger empty:hidden">
              {error}
            </p>
            <div role="status" className="empty:hidden">
              {outcome === 'confirm' && (
                <p className="rounded-md border border-control bg-surface px-3 py-2">
                  {CONFIRM_EMAIL}
                </p>
              )}
              {outcome === 'exists' && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-control bg-surface px-3 py-2">
                  <span>{ACCOUNT_EXISTS}</span>
                  <button type="button" className="btn" onClick={logInInstead}>
                    Log in instead
                  </button>
                </div>
              )}
            </div>

            <button type="submit" className="btn btn-primary w-full" disabled={busy}>
              {busy ? 'Please wait…' : isLogin ? 'Log in' : 'Create account'}
            </button>
          </form>

          <p className="mt-6 text-muted">
            {isLogin ? 'No account yet?' : 'Already have an account?'}{' '}
            <button
              type="button"
              className="font-medium text-text underline underline-offset-2"
              onClick={() => switchTo(isLogin ? 'signup' : 'login')}
            >
              {isLogin ? 'Create an account' : 'Log in'}
            </button>
          </p>
        </div>
      </main>

      <aside className="hidden border-l border-divider bg-surface px-12 py-12 lg:flex lg:flex-col lg:justify-center">
        <ExampleAnswer />
      </aside>
    </div>
  )
}
