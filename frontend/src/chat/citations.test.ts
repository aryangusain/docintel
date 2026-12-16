import { describe, expect, it } from 'vitest'
import { segmentAnswer } from './citations'
import type { Citation } from './types'
import fixture from '../../../fixtures/citation_cases.json'

const cite = (n: number): Citation => ({
  n,
  chunk_id: `c${n}`,
  document_id: 'd1',
  filename: 'manual.pdf',
  page_number: n,
  section: null,
  snippet: 'text',
})

const shape = (text: string, citations: Citation[]) =>
  segmentAnswer(text, citations).map((s) => (s.type === 'text' ? s.text : s.citation.n))

describe('segmentAnswer', () => {
  it('turns valid numbers into citations', () => {
    expect(shape('Warranty is 2 years [1].', [cite(1)])).toEqual(['Warranty is 2 years ', 1, '.'])
  })

  it('keeps invalid numbers as text, also inside a mixed group', () => {
    expect(shape('A [1, 9] B [7]', [cite(1)])).toEqual(['A ', 1, '[9] B [7]'])
    expect(shape('A [2,1]', [cite(1), cite(2)])).toEqual(['A ', 2, 1])
  })

  it('ignores brackets that are not citations', () => {
    expect(shape('See [a] and [] and [12345]', [cite(1)])).toEqual(['See [a] and [] and [12345]'])
  })

  it('returns plain text without citations', () => {
    expect(shape('No sources here.', [])).toEqual(['No sources here.'])
    expect(shape('', [])).toEqual([])
  })
})

describe('shared citation fixture (same cases as the backend)', () => {
  it.each(fixture.cases)('$answer', ({ answer, valid, rendered }) => {
    const segments = segmentAnswer(answer, valid.map(cite))
    const text = segments.map((s) => (s.type === 'text' ? s.text : `{${s.citation.n}}`)).join('')
    expect(text).toBe(rendered)
    const order = [...new Set(segments.flatMap((s) => (s.type === 'cite' ? [s.citation.n] : [])))]
    expect(order).toEqual(valid)
  })
})
