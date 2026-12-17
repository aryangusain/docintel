import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { CircleAlert, Eye, EyeOff, LoaderCircle } from 'lucide-react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { Wordmark } from '../components/Wordmark'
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
  const [showPassword, setShowPassword] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(() => linkError(location.search, location.hash))
  const [outcome, setOutcome] = useState<Outcome>(null)
  const passwordRef = useRef<HTMLInputElement>(null)
  const errorRef = useRef<HTMLDivElement>(null)
  const confirmRef = useRef<HTMLParagraphElement>(null)
  const logInInsteadRef = useRef<HTMLButtonElement>(null)
  // The fields are disabled while busy, so focus is lost: put it on the result once they are back.
  const refocus = useRef<{ current: HTMLElement | null } | null>(null)
  const id = useId()

  useEffect(() => {
    if (busy || !refocus.current) return
    refocus.current.current?.focus()
    refocus.current = null
  }, [busy, error, outcome])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setOutcome(null)
    let next: { current: HTMLElement | null } | null = null
    try {
      if (mode === 'login') {
        const { error } = await supabase.auth.signInWithPassword({ email, password })
        if (error) {
          setError(error.message)
          next = errorRef
        }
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
        ) {
          setOutcome('exists')
          next = logInInsteadRef
        } else if (error) {
          setError(error.message)
          next = errorRef
        } else if (!data.session) {
          setOutcome('confirm')
          next = confirmRef
        }
      }
    } catch {
      setError('Could not reach the sign-in service. Try again.')
      next = errorRef
    } finally {
      refocus.current = next
      setBusy(false)
    }
  }

  function switchTo(next: Mode) {
    setMode(next)
    setError(null)
    setOutcome(null)
    setPassword('')
    setShowPassword(false)
  }

  function logInInstead() {
    switchTo('login') // keeps the typed email
    passwordRef.current?.focus()
  }

  const isLogin = mode === 'login'
  return (
    <div className="grid min-h-dvh lg:grid-cols-2">
      <main className="flex flex-col px-6 py-5 sm:px-12">
        <header>
          <Link to="/" className="inline-flex rounded-sm">
            <Wordmark inset={false} size="lg" />
          </Link>
        </header>
        <div className="flex flex-1 flex-col py-12 sm:justify-center">
          <div className="w-full max-w-sm">
            <h1 className="text-heading">{isLogin ? 'Log in' : 'Create an account'}</h1>
            <p className="mt-2 text-muted">
              {isLogin
                ? 'Log in to ask questions about your documents and check every answer.'
                : 'Create an account to upload documents and ask questions about them.'}
            </p>

            <form
              onSubmit={submit}
              className="mt-8 space-y-4"
              aria-busy={busy}
              aria-describedby={error ? `${id}-error` : undefined}
            >
              <div>
                <label htmlFor={`${id}-email`} className="mb-1.5 block font-medium">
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
                  disabled={busy}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
              <div>
                <label htmlFor={`${id}-password`} className="mb-1.5 block font-medium">
                  Password
                </label>
                <div className="relative">
                  <input
                    id={`${id}-password`}
                    ref={passwordRef}
                    className="field pr-11"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete={isLogin ? 'current-password' : 'new-password'}
                    minLength={isLogin ? undefined : 6}
                    required
                    disabled={busy}
                    aria-describedby={isLogin ? undefined : `${id}-password-hint`}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-ghost absolute inset-y-0.5 right-0.5 px-2.5"
                    aria-label="Show password"
                    aria-pressed={showPassword}
                    aria-controls={`${id}-password`}
                    onClick={() => setShowPassword((v) => !v)}
                  >
                    {showPassword ? (
                      <EyeOff aria-hidden="true" className="size-4" />
                    ) : (
                      <Eye aria-hidden="true" className="size-4" />
                    )}
                  </button>
                </div>
                {!isLogin && (
                  <p id={`${id}-password-hint`} className="mt-1.5 text-small text-muted">
                    At least 6 characters.
                  </p>
                )}
              </div>

              <div id={`${id}-error`} ref={errorRef} tabIndex={-1} role="alert">
                {error && (
                  <p className="flex items-start gap-2 rounded-md border border-danger px-3 py-2 text-danger">
                    <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                    <span>{error}</span>
                  </p>
                )}
              </div>
              <div role="status" className="empty:hidden">
                {outcome === 'confirm' && (
                  <p
                    ref={confirmRef}
                    tabIndex={-1}
                    className="rounded-md border border-control bg-surface px-3 py-2"
                  >
                    {CONFIRM_EMAIL}
                  </p>
                )}
                {outcome === 'exists' && (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-control bg-surface px-3 py-2">
                    <span>{ACCOUNT_EXISTS}</span>
                    <button
                      ref={logInInsteadRef}
                      type="button"
                      className="btn"
                      onClick={logInInstead}
                    >
                      Log in instead
                    </button>
                  </div>
                )}
              </div>

              <button type="submit" className="btn btn-primary w-full" disabled={busy}>
                {busy && (
                  <LoaderCircle aria-hidden="true" className="size-4 motion-safe:animate-spin" />
                )}
                {busy
                  ? isLogin
                    ? 'Logging in…'
                    : 'Creating account…'
                  : isLogin
                    ? 'Log in'
                    : 'Create account'}
              </button>
            </form>

            <p className="mt-6 text-muted">
              {isLogin ? 'No account yet?' : 'Already have an account?'}{' '}
              <button
                type="button"
                className="font-medium text-text underline underline-offset-2 disabled:cursor-not-allowed disabled:opacity-55"
                disabled={busy}
                onClick={() => switchTo(isLogin ? 'signup' : 'login')}
              >
                {isLogin ? 'Create an account' : 'Log in'}
              </button>
            </p>
          </div>
        </div>
      </main>

      {/* Same example, caption and frame as the landing hero. */}
      <aside className="hidden items-center border-l border-divider px-12 py-12 lg:flex">
        <div className="mx-auto w-full max-w-xl">
          <ExampleAnswer />
        </div>
      </aside>
    </div>
  )
}
