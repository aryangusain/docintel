import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { emitAuth, makeSession, resetAuth, supabase } from '../test/supabaseMock'
import { AuthProvider } from './AuthProvider'
import { nextAuthState, type AuthState } from './context'
import { CONFIRM_EMAIL } from './LoginPage'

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
    await screen.findByRole('heading', { name: 'Log in to your library' })
    fill()
    fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid login credentials')
  })

  it('asks to confirm the email when sign-up returns no session', async () => {
    supabase.auth.signUp.mockResolvedValue({ data: { session: null, user: null }, error: null })
    renderApp('/login')
    fireEvent.click(await screen.findByRole('button', { name: 'Create an account' }))
    fill()
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByText(CONFIRM_EMAIL)).toBeInTheDocument()
    expect(supabase.auth.signUp).toHaveBeenCalledWith({
      email: 'ada@example.com',
      password: 'secret123',
      options: { emailRedirectTo: window.location.origin },
    })
  })
})

describe('signed-in app', () => {
  beforeEach(() => resetAuth(makeSession('user-1')))

  it('logs out back to the login page', async () => {
    fetchMock.mockResolvedValue(new Response('[]', { status: 200 }))
    renderApp('/documents')
    fireEvent.click(await screen.findByRole('button', { name: 'Log out' }))
    expect(await screen.findByRole('heading', { name: 'Log in to your library' })).toBeVisible()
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
