import { ApiError, apiFetch } from '../lib/api'
import { readSSE } from './sse'
import type { Citation, QA } from './types'

export const INTERRUPTED = 'The answer was interrupted.'

const ERROR_MESSAGES: Record<string, string> = {
  rate_limited: 'The AI service is busy. Wait a moment and ask again.',
  unavailable: 'The AI service is unavailable right now. Try again later.',
  incomplete: 'The answer could not be completed. Try asking again.',
}
const UNKNOWN_ERROR = 'Something went wrong while answering. Try again.'

export function streamErrorMessage(code: unknown): string {
  return (typeof code === 'string' && ERROR_MESSAGES[code]) || UNKNOWN_ERROR
}

function parse(data: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(data)
    return value && typeof value === 'object' ? (value as Record<string, unknown>) : null
  } catch {
    return null
  }
}

function isCitation(v: unknown): v is Citation {
  const c = v as Partial<Record<keyof Citation, unknown>> | null
  return (
    !!c &&
    Number.isInteger(c.n) &&
    typeof c.chunk_id === 'string' &&
    typeof c.document_id === 'string' &&
    typeof c.filename === 'string' &&
    (c.page_number === null || Number.isInteger(c.page_number)) &&
    (c.section === null || typeof c.section === 'string') &&
    typeof c.snippet === 'string'
  )
}

/**
 * Asks one question and reports progress through update(). Never throws: every outcome
 * (done, server error, HTTP error, stream cut, abort) ends in a final status.
 */
export async function streamAnswer(
  question: string,
  documentIds: string[] | null,
  signal: AbortSignal,
  update: (patch: (qa: QA) => Partial<QA>) => void,
): Promise<void> {
  try {
    const res = await apiFetch('/api/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(documentIds ? { question, document_ids: documentIds } : { question }),
      signal,
    })
    if (!res.body) throw new Error('empty body')
    for await (const { event, data } of readSSE(res.body)) {
      const payload = parse(data)
      if (event === 'token') {
        const text = payload?.text
        if (typeof text === 'string')
          update((qa) => ({ text: qa.text + text, status: 'streaming' }))
      } else if (event === 'done') {
        const citations = Array.isArray(payload?.citations) ? payload.citations : []
        update(() => ({
          status: 'done',
          citations: citations.filter(isCitation),
          abstain:
            payload?.abstain === 'no_match' || payload?.abstain === 'insufficient'
              ? payload.abstain
              : null,
          unsupported: payload?.unsupported === true,
          truncated: payload?.truncated === true,
        }))
        return
      } else if (event === 'error') {
        update(() => ({ status: 'error', error: streamErrorMessage(payload?.code) }))
        return
      }
    }
    update(() => ({ status: 'error', error: INTERRUPTED }))
  } catch (err) {
    if (signal.aborted) update(() => ({ status: 'stopped' }))
    else if (err instanceof ApiError) update(() => ({ status: 'error', error: err.message }))
    else update(() => ({ status: 'error', error: INTERRUPTED }))
  }
}
