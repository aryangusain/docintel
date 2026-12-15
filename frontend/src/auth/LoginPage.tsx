import { useId, useRef, useState, type FormEvent } from 'react'
import { SHELL_INSET, Wordmark } from '../components/Wordmark'
import { supabase } from '../lib/supabase'

type Mode = 'login' | 'signup'
type Outcome = 'confirm' | 'exists' | null

export const CONFIRM_EMAIL = 'Check your email to confirm your account.'
export const ACCOUNT_EXISTS = 'An account with this email already exists.'

export function LoginPage() {
  const [mode, setMode] = useState<Mode>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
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
          options: { emailRedirectTo: window.location.origin },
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
                ref={passwordRef}
                className="field"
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

/** Static illustration of the product, not real data. */
function ExampleAnswer() {
  return (
    <figure className="max-w-md">
      <figcaption className="text-small text-muted">Example</figcaption>
      <div className="mt-3 rounded-md border border-divider bg-bg p-5">
        <p className="text-small text-muted">How long is the pump covered by the warranty?</p>
        <p className="mt-2">
          The pump is covered for 24 months from the date of purchase
          <span className="data ml-1 text-evidence">[1]</span>.
        </p>
        <div className="mt-4 border-t border-divider pt-4">
          <p className="data text-muted">
            <span className="text-evidence">[1]</span> pump-manual.pdf, page 12
          </p>
          <p className="mt-2 text-small text-muted">
            Section 7. Warranty.{' '}
            <mark className="rounded-sm bg-evidence px-0.5 text-bg">
              The manufacturer warrants the pump for 24 months from the date of purchase
            </mark>{' '}
            against defects in materials and workmanship.
          </p>
        </div>
      </div>
    </figure>
  )
}
