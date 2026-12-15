import { supabase } from './supabase'

export const SESSION_ENDED = 'Your session has ended. Log in again.'
export const NETWORK_ERROR = 'Could not reach the server. Check your connection and try again.'
export const GENERIC_ERROR = 'Something went wrong on the server. Try again.'

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/** The backend's user-facing message, or a generic one. Never shows raw server output. */
async function errorMessage(res: Response): Promise<string> {
  if (res.status !== 503 && (res.status < 400 || res.status >= 500)) return GENERIC_ERROR
  let body: unknown
  try {
    body = await res.json()
  } catch {
    return GENERIC_ERROR
  }
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    const msg = (detail[0] as { msg?: unknown } | undefined)?.msg
    if (typeof msg === 'string' && msg) return msg
  }
  return GENERIC_ERROR
}

async function endSession(): Promise<never> {
  // Local only: the token is already invalid. SIGNED_OUT sends the app to /login.
  await supabase.auth.signOut({ scope: 'local' })
  throw new ApiError(401, SESSION_ENDED)
}

/** fetch() for /api with the user's bearer token. Throws ApiError; an abort rethrows as-is. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  // getSession() refreshes an expired access token before returning it.
  const { data } = await supabase.auth.getSession()
  const token = data.session?.access_token
  if (!token) return endSession()

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  let res: Response
  try {
    res = await fetch(path, { ...init, headers })
  } catch (err) {
    if (init.signal?.aborted) throw err
    throw new ApiError(0, NETWORK_ERROR)
  }
  if (res.ok) return res
  if (res.status === 401) return endSession()
  throw new ApiError(res.status, await errorMessage(res))
}

export function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : GENERIC_ERROR
}
