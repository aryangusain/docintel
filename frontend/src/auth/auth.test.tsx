import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { emitAuth, makeSession, resetAuth, supabase } from '../test/supabaseMock'
import { AuthProvider } from './AuthProvider'
import { nextAuthState, type AuthState } from './context'
import { ACCOUNT_EXISTS, CONFIRM_EMAIL, LINK_EXPIRED, LINK_INVALID } from './LoginPage'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

const fetchMock = vi.fn<typeof fetch>()

function renderApp(path: string) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  )
}

beforeEach(() => vi.stubGlobal('fetch', fetchMock))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('nextAuthState', () => {
  it('keeps the same object for the same user, whatever the token', () => {
    const prev = nextAuthState({ status: 'loading' }, makeSession('u1', 'a@x.io', 't1'))
    expect(nextAuthState(prev, makeSession('u1', 'a@x.io', 't2'))).toBe(prev)
  })

  it('changes for another user and for sign-out', () => {
    const prev: AuthState = { status: 'signedIn', user: { id: 'u1', email: 'a@x.io' } }
    expect(nextAuthState(prev, makeSession('u2', 'b@x.io'))).toEqual({
      status: 'signedIn',
      user: { id: 'u2', email: 'b@x.io' },
    })
    expect(nextAuthState(prev, null)).toEqual({ status: 'signedOut' })
  })
})

describe('login page', () => {
  beforeEach(() => resetAuth(null))

  function fill() {
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'ada@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret123' } })
  }

  it('shows a login error', async () => {
    supabase.auth.signInWithPassword.mockResolvedValue({
      data: { session: null },
      error: { message: 'Invalid login credentials' },
    })
    renderApp('/documents')
    await screen.findByRole('heading', { name: 'Log in' })
    fill()
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid login credentials')
  })

  async function signUp() {
    renderApp('/login')
    fireEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
    fill()
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
  }

  it('asks to confirm the email for a new account', async () => {
    supabase.auth.signUp.mockResolvedValue({
      data: { session: null, user: { id: 'u1', identities: [{ id: 'i1' }] } },
      error: null,
    })
    await signUp()
    expect(await screen.findByText(CONFIRM_EMAIL)).toBeInTheDocument()
    expect(screen.queryByText(ACCOUNT_EXISTS)).not.toBeInTheDocument()
    expect(supabase.auth.signUp).toHaveBeenCalledWith({
      email: 'ada@example.com',
      password: 'secret123',
      options: { emailRedirectTo: `${window.location.origin}/login` },
    })
  })

  it.each([
    [
      'a user with no identities',
      { data: { session: null, user: { id: 'u1', identities: [] } }, error: null },
    ],
    [
      'the user_already_exists error',
      {
        data: { session: null, user: null },
        error: { message: 'User already registered', code: 'user_already_exists' },
      },
    ],
  ])('says the account exists for %s, and Log in instead keeps the email', async (_, result) => {
    supabase.auth.signUp.mockResolvedValue(result)
    await signUp()
    expect(await screen.findByText(ACCOUNT_EXISTS)).toBeInTheDocument()
    expect(screen.queryByText(CONFIRM_EMAIL)).not.toBeInTheDocument()
    expect(screen.queryByText('User already registered')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Log in instead' }))
    expect(screen.getByRole('heading', { name: 'Log in' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email')).toHaveValue('ada@example.com')
    expect(screen.getByLabelText('Password')).toHaveFocus()
  })

  it('shows other sign-up errors as-is', async () => {
    supabase.auth.signUp.mockResolvedValue({
      data: { session: null, user: null },
      error: { message: 'Password is too weak', code: 'weak_password' },
    })
    await signUp()
    expect(await screen.findByRole('alert')).toHaveTextContent('Password is too weak')
  })
})

describe('email confirmation link', () => {
  it('sends a confirmed, signed-in user from /login to /documents', async () => {
    resetAuth(makeSession('user-1'))
    fetchMock.mockResolvedValue(new Response('[]', { status: 200 }))
    renderApp('/login')
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
  })

  it.each([
    [
      '/login#error=access_denied&error_code=otp_expired&error_description=Email+link+is+invalid+or+has+expired',
      LINK_EXPIRED,
    ],
    ['/login?error=access_denied&error_code=otp_expired', LINK_EXPIRED],
    ['/login#error=server_error&error_description=Call+0800+now', LINK_INVALID],
  ])('explains a failed link (%s) in our own words', async (path, message) => {
    resetAuth(null)
    renderApp(path)
    expect(await screen.findByRole('alert')).toHaveTextContent(message)
    expect(screen.queryByText(/Call 0800/)).not.toBeInTheDocument()
  })
})

describe('signed-in app', () => {
  beforeEach(() => resetAuth(makeSession('user-1')))

  it('logs out back to the login page', async () => {
    fetchMock.mockResolvedValue(new Response('[]', { status: 200 }))
    renderApp('/documents')
    fireEvent.click(await screen.findByRole('button', { name: 'Log out' }))
    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeVisible()
  })

  it('ignores repeated SIGNED_IN and TOKEN_REFRESHED for the same user', async () => {
    const signals: AbortSignal[] = []
    fetchMock.mockImplementation((_url, init) => {
      signals.push(init!.signal!)
      return new Promise<Response>(() => {}) // a request still in flight
    })
    renderApp('/documents')
    await screen.findByText('Loading documents…')
    expect(fetchMock).toHaveBeenCalledTimes(1)

    act(() => emitAuth('SIGNED_IN', makeSession('user-1', 'ada@example.com', 'token-1')))
    act(() => emitAuth('TOKEN_REFRESHED', makeSession('user-1', 'ada@example.com', 'token-2')))
    await act(async () => {})

    expect(signals[0].aborted).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
    expect(screen.getByText('Loading documents…')).toBeInTheDocument()

    act(() => emitAuth('SIGNED_IN', makeSession('user-2', 'bob@example.com', 'token-3')))
    await act(async () => {})
    expect(signals[0].aborted).toBe(true) // another user gets fresh page state
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
