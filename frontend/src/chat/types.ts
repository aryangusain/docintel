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
  /** Why the answer was refused: nothing relevant found, or the sources lack the answer. */
  abstain: 'no_match' | 'insufficient' | null
  /** Finished without one valid citation: shown with a warning. */
  unsupported: boolean
  truncated: boolean
  error: string | null
}

export function sourceLabel(c: Citation): string {
  if (c.page_number !== null) return `${c.filename}, page ${c.page_number}`
  if (c.section) return `${c.filename}, ${c.section}`
  return c.filename
}

const oneLine = (s: string) => s.split(/\s+/).join(' ').trim()

/** The label shown under the filename in the source panel: page, else section. */
export function locationLabel(c: Citation): string | null {
  if (c.page_number !== null) return `page ${c.page_number}`
  return c.section
}

/**
 * The passage as display lines. When the header already shows the section and the passage
 * starts with the same heading, that line is skipped. Display only: snippet is never changed.
 */
export function passageLines(c: Citation): string[] {
  const lines = c.snippet.split(/\r\n|\r|\n/).filter((l) => l.trim() !== '')
  const sectionShown = c.page_number === null && c.section
  if (sectionShown && lines.length > 1 && oneLine(lines[0]) === oneLine(c.section ?? '')) {
    return lines.slice(1)
  }
  return lines
}
