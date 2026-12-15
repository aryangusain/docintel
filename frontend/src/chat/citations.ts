import type { Citation } from './types'

export type Segment = { type: 'text'; text: string } | { type: 'cite'; citation: Citation }

// Same pattern as the backend (app/generation/citations.py).
const CITATION = /\[(\d{1,4}(?:\s*,\s*\d{1,4})*)\]/g

/**
 * Splits a finished answer into text and citation segments. Only numbers the server returned
 * as citations become cite segments: in "[1, 9]" with only 1 valid, "9" stays text.
 */
export function segmentAnswer(text: string, citations: Citation[]): Segment[] {
  const byNumber = new Map(citations.map((c) => [c.n, c]))
  const out: Segment[] = []
  const pushText = (t: string) => {
    if (!t) return
    const last = out[out.length - 1]
    if (last?.type === 'text') last.text += t
    else out.push({ type: 'text', text: t })
  }
  let pos = 0
  for (const match of text.matchAll(CITATION)) {
    pushText(text.slice(pos, match.index))
    const group = match[0]
    let inner = 0
    for (const num of group.matchAll(/\d+/g)) {
      const citation = byNumber.get(Number(num[0]))
      if (!citation) continue
      pushText(group.slice(inner, num.index))
      out.push({ type: 'cite', citation })
      inner = num.index + num[0].length
    }
    pushText(group.slice(inner))
    pos = match.index + group.length
  }
  pushText(text.slice(pos))
  return out
}
