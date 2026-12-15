import type { Citation } from './types'

export type Segment = { type: 'text'; text: string } | { type: 'cite'; citation: Citation }

// Same pattern as the backend (app/generation/citations.py).
const CITATION = /\[(\d{1,4}(?:\s*,\s*\d{1,4})*)\]/g

/**
 * Splits a finished answer into text and citation segments. Only numbers the server returned
 * as citations become cite segments, each shown as its own [n]: "[1, 2]" becomes [1][2]. In a
 * mixed group the invalid numbers stay visible as text ("[1, 9]" gives [1] and "[9]"); a group
 * with no valid number is left exactly as written.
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
    pos = match.index + match[0].length
    const numbers = match[1].split(',').map((n) => Number(n.trim()))
    if (!numbers.some((n) => byNumber.has(n))) {
      pushText(match[0])
      continue
    }
    for (const n of numbers) {
      const citation = byNumber.get(n)
      if (citation) out.push({ type: 'cite', citation })
      else pushText(`[${n}]`)
    }
  }
  pushText(text.slice(pos))
  return out
}
