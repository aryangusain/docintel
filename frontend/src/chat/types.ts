export interface Citation {
  n: number
  chunk_id: string
  document_id: string
  filename: string
  page_number: number | null
  section: string | null
  /** The whole chunk text. */
  snippet: string
}

export type AnswerStatus = 'searching' | 'streaming' | 'done' | 'error' | 'stopped'

export interface QA {
  id: string
  question: string
  text: string
  status: AnswerStatus
  citations: Citation[]
  noContext: boolean
  truncated: boolean
  error: string | null
}

export function sourceLabel(c: Citation): string {
  if (c.page_number !== null) return `${c.filename}, page ${c.page_number}`
  if (c.section) return `${c.filename}, ${c.section}`
  return c.filename
}
