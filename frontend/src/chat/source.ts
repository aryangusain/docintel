import { ApiError, apiFetch } from '../lib/api'

export interface SourceLink {
  url: string
  expiresIn: number
}

export interface SourceContext {
  before: string
  highlight: string
  after: string
}

/** 404: the document was deleted (or never was the user's). Other failures reject. */
async function getJson(path: string, signal: AbortSignal): Promise<unknown | null> {
  try {
    return await (await apiFetch(path, { signal })).json()
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null
    throw err
  }
}

/** A short-lived signed link to a PDF, or null if the document is gone. Only https links. */
export async function fetchSourceLink(
  documentId: string,
  signal: AbortSignal,
): Promise<SourceLink | null> {
  const body = (await getJson(
    `/api/documents/${encodeURIComponent(documentId)}/source-url`,
    signal,
  )) as { url?: unknown; expires_in?: unknown } | null
  if (body === null) return null
  if (typeof body.url !== 'string' || typeof body.expires_in !== 'number') {
    throw new Error('bad source link')
  }
  let url: URL
  try {
    url = new URL(body.url)
  } catch {
    throw new Error('bad source link')
  }
  if (url.protocol !== 'https:') throw new Error('bad source link')
  return { url: url.href, expiresIn: body.expires_in }
}

/** The cited chunk with its neighbors as three strings, or null if the document is gone. */
export async function fetchSourceContext(
  documentId: string,
  chunkId: string,
  signal: AbortSignal,
): Promise<SourceContext | null> {
  const body = (await getJson(
    `/api/documents/${encodeURIComponent(documentId)}/chunks/${encodeURIComponent(chunkId)}/context`,
    signal,
  )) as Partial<Record<keyof SourceContext, unknown>> | null
  if (body === null) return null
  const { before, highlight, after } = body
  if (typeof before !== 'string' || typeof highlight !== 'string' || typeof after !== 'string') {
    throw new Error('bad source context')
  }
  return { before, highlight, after }
}

/** Refresh a link this long before it expires (about every 4 minutes for 5-minute links). */
export const REFRESH_MARGIN_S = 60
export const MIN_REFRESH_S = 30
