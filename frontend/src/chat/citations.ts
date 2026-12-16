import type { Citation } from './types'

export type Segment = { type: 'text'; text: string } | { type: 'cite'; citation: Citation }

// Same pattern as the backend (app/generation/citations.py); both are tested against
// fixtures/citation_cases.json: [1], [1, 2], [1-3] (hyphen or en dash), [Source 1], [Sources 1, 2].
const PART = '[0-9]{1,4}(?:[ \\t]*[-\u2013][ \\t]*[0-9]{1,4})?'
const CITATION = new RegExp(`\\[(?:sources?[ \\t]+)?(${PART}(?:[ \\t]*,[ \\t]*${PART})*)\\]`, 'gi')
const RANGE = /^([0-9]+)[ \t]*[-\u2013][ \t]*([0-9]+)$/

/**
 * The citations one group part stands for, or null. A range is all-or-nothing: every number in
 * it must be a citation the server returned (the server applies the same rule to its sources).
 */
function expand(part: string, byNumber: Map<number, Citation>): Citation[] | null {
  const range = RANGE.exec(part.trim())
  const [lo, hi] = range ? [Number(range[1]), Number(range[2])] : [Number(part), Number(part)]
  if (lo > hi || hi - lo >= byNumber.size) return null // also bounds the loop below
  const out: Citation[] = []
  for (let n = lo; n <= hi; n++) {
    const citation = byNumber.get(n)
    if (!citation) return null
    out.push(citation)
  }
  return out
}

/**
 * Splits a finished answer into text and citation segments. Only numbers the server returned
 * as citations become cite segments, each shown as its own [n]: "[1, 2]" becomes [1][2]. In a
 * mixed group the invalid parts stay visible as text ("[1, 9]" gives [1] and "[9]"); a group
 * with no valid part is left exactly as written.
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
    const parts = match[1].split(',').map((p) => ({ raw: p.trim(), cites: expand(p, byNumber) }))
    if (!parts.some((p) => p.cites)) {
      pushText(match[0])
      continue
    }
    for (const { raw, cites } of parts) {
      if (cites) for (const citation of cites) out.push({ type: 'cite', citation })
      else pushText(`[${raw}]`)
    }
  }
  pushText(text.slice(pos))
  return out
}
