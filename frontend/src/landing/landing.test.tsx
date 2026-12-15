import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { AuthProvider } from '../auth/AuthProvider'
import { LoginPage } from '../auth/LoginPage'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { githubUrl } from '../lib/env'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

function renderAt(path: string) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  )
}

beforeEach(() =>
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => jsonResponse([])),
  ),
)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

describe('landing page', () => {
  it('offers Log in and Create account when signed out', async () => {
    resetAuth(null)
    renderAt('/')
    expect(
      screen.getByRole('heading', { level: 1, name: 'Ask your documents. Check every answer.' }),
    ).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/login')
    const signUps = screen.getAllByRole('link', { name: 'Create account' })
    expect(signUps).toHaveLength(2) // header and hero
    signUps.forEach((link) => expect(link).toHaveAttribute('href', '/login?mode=signup'))
    expect(screen.queryByRole('link', { name: 'Open DocIntel' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
  })

  it('offers Open DocIntel instead when signed in', async () => {
    resetAuth(makeSession())
    renderAt('/')
    const open = await screen.findAllByRole('link', { name: 'Open DocIntel' })
    open.forEach((link) => expect(link).toHaveAttribute('href', '/documents'))
    expect(screen.queryByRole('link', { name: 'Log in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Create account' })).not.toBeInTheDocument()
  })

  it('shows neither set of buttons while the session loads', () => {
    resetAuth(makeSession())
    renderAt('/') // INITIAL_SESSION has not arrived yet
    expect(screen.queryByRole('link', { name: 'Log in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Create account' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open DocIntel' })).not.toBeInTheDocument()
  })

  it('opens the login page in sign-up mode from Create account', async () => {
    resetAuth(null)
    renderAt('/')
    fireEvent.click((await screen.findAllByRole('link', { name: 'Create account' }))[0])
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Create an account' }),
    ).toBeInTheDocument()
  })

  it('shows the GitHub link only for an https VITE_GITHUB_URL', async () => {
    resetAuth(null)
    vi.stubEnv('VITE_GITHUB_URL', 'https://github.com/example/docintel')
    const { unmount } = renderAt('/')
    expect(await screen.findByRole('link', { name: 'GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/example/docintel',
    )
    unmount()
    vi.stubEnv('VITE_GITHUB_URL', '')
    renderAt('/')
    await screen.findByRole('link', { name: 'Log in' })
    expect(screen.queryByRole('link', { name: 'GitHub' })).not.toBeInTheDocument()
  })

  it('accepts only https repository URLs', () => {
    expect(githubUrl({ VITE_GITHUB_URL: 'https://github.com/a/b' })).toBe('https://github.com/a/b')
    expect(githubUrl({ VITE_GITHUB_URL: 'javascript:alert(1)' })).toBeNull()
    expect(githubUrl({ VITE_GITHUB_URL: 'http://github.com/a/b' })).toBeNull()
    expect(githubUrl({})).toBeNull()
  })
})

describe('example answer', () => {
  it('starts open, labelled Example, and [1] toggles the passage', () => {
    render(<ExampleAnswer />)
    expect(screen.getByRole('figure', { name: 'Example' })).toBeInTheDocument()
    const cite = screen.getByRole('button', { name: 'Source 1: pump-manual.pdf, page 12' })
    expect(cite).toHaveTextContent('[1]')
    expect(cite).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/manufacturer warrants the pump/)).toBeInTheDocument()

    fireEvent.click(cite)
    expect(cite).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/manufacturer warrants the pump/)).not.toBeInTheDocument()

    fireEvent.click(cite)
    expect(screen.getByText(/manufacturer warrants the pump/)).toBeInTheDocument()
  })

  it('is the same component on the login page', () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    )
    expect(screen.getByRole('figure', { name: 'Example' })).toBeInTheDocument()
  })
})
