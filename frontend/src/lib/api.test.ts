import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeSession, resetAuth, supabase } from '../test/supabaseMock'
import { jsonResponse } from '../test/http'
import { ApiError, GENERIC_ERROR, NETWORK_ERROR, SESSION_ENDED, apiFetch } from './api'

vi.mock('./supabase', () => import('../test/supabaseMock'))

const fetchMock = vi.fn<typeof fetch>()

beforeEach(() => {
  resetAuth(makeSession())
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function failure(): Promise<ApiError> {
  const err = await apiFetch('/api/documents').catch((e: unknown) => e)
  expect(err).toBeInstanceOf(ApiError)
  return err as ApiError
}

describe('apiFetch', () => {
  it('sends the bearer token', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))
    await apiFetch('/api/documents', { headers: { 'X-Test': '1' } })
    const headers = new Headers(fetchMock.mock.calls[0][1]?.headers)
    expect(headers.get('Authorization')).toBe('Bearer token-1')
    expect(headers.get('X-Test')).toBe('1')
  })

  it('signs out locally on 401', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'Not authenticated' }, 401))
    const err = await failure()
    expect(err.status).toBe(401)
    expect(err.message).toBe(SESSION_ENDED)
    expect(supabase.auth.signOut).toHaveBeenCalledWith({ scope: 'local' })
  })

  it('signs out without calling the API when there is no session', async () => {
    resetAuth(null)
    expect((await failure()).status).toBe(401)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('shows a string detail as-is', async () => {
    fetchMock.mockResolvedValue(jsonResponse({ detail: 'Daily quota reached.' }, 429))
    expect((await failure()).message).toBe('Daily quota reached.')
  })

  it('uses the first msg of a 422 list', async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { detail: [{ loc: ['body', 'q'], msg: 'Field required', type: 'missing' }] },
        422,
      ),
    )
    expect((await failure()).message).toBe('Field required')
  })

  it('hides server errors and unreadable bodies', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Traceback: secret' }, 500))
    expect((await failure()).message).toBe(GENERIC_ERROR)
    fetchMock.mockResolvedValueOnce(new Response('<html>', { status: 400 }))
    expect((await failure()).message).toBe(GENERIC_ERROR)
  })

  it('reports network failures', async () => {
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'))
    const err = await failure()
    expect(err.status).toBe(0)
    expect(err.message).toBe(NETWORK_ERROR)
  })

  it('rethrows an abort unchanged', async () => {
    const controller = new AbortController()
    controller.abort()
    const abort = new DOMException('Aborted', 'AbortError')
    fetchMock.mockRejectedValue(abort)
    await expect(apiFetch('/api/documents', { signal: controller.signal })).rejects.toBe(abort)
  })
})
